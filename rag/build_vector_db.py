"""从配置中的 OCR 教材构建一个可断点续建的 Chroma 集合。

在项目根目录运行 python -m rag.build_vector_db --dry-run 预演。
正式建库需设置 DASHSCOPE_API_KEY。项目位于 NFS 时，建库和查询都要先执行
export COURSE_TUTOR_CHROMA_DIR="$HOME/.local/share/course-tutor/chroma_db"
运行 python -m rag.build_vector_db 建库或续建。--rebuild 强制新建版本。
"""

import argparse
import fcntl
import hashlib
import json
import math
import os
import subprocess
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

from pypdf import PdfReader
from requests.exceptions import RequestException

from rag.build_vector import VectorStoreService
from rag.vector_store import chroma_client, read_manifest, store_paths
from utils.config_handler import chroma_conf, rag_conf
from utils.path_tool import get_abs_path


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def prepare_build():
    """复用分块流程，避免将过期的 JSONL 当成当前教材。"""
    service = VectorStoreService()
    books = []
    for info in service.load_textbook_config():
        pdf = Path(get_abs_path(chroma_conf["data_path"])) / info["filename"]
        with pdf.open("rb") as stream:
            pages = len(PdfReader(stream).pages)
        books.append({**info, "file_hash": file_hash(pdf), "page_count": pages})

    chunks = service.prepare_chunks()
    counts = Counter(doc.metadata["book_id"] for doc in chunks)
    for book in books:
        book["chunk_count"] = counts[book["book_id"]]
        if not book["chunk_count"]:
            raise ValueError(f"教材缺少文本块：{book['book_id']}")

    digest = hashlib.sha256()
    for doc in chunks:
        digest.update(json.dumps([doc.page_content, doc.metadata], sort_keys=True).encode())
    plan = {
        "collection_name": chroma_conf["collection_name"],
        "embedding_model": rag_conf["embedding_model_name"],
        "chunk_size": chroma_conf["chunk_size"],
        "chunk_overlap": chroma_conf["chunk_overlap"],
        "separators": chroma_conf["separators"],
        "cleaner_version": file_hash(Path(get_abs_path("utils/text_cleaner.py"))),
        "textbooks": books,
        "chunk_count": len(chunks),
        "chunks_hash": digest.hexdigest(),
    }
    plan["fingerprint"] = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
    return plan, {doc.metadata["chunk_id"]: doc for doc in chunks}


def write_manifest(path: Path, state: dict):
    """同一文件系统内原子替换，查询者不会读到半份记录。"""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def checked_ids(collection, docs: dict) -> set:
    """对照真实库存，只有正文及元数据都相符的块才能跳过。"""
    rows = collection.get(include=["documents", "metadatas"])
    return {
        key for key, text, meta in zip(rows["ids"], rows["documents"], rows["metadatas"])
        if key in docs and docs[key].page_content == text and docs[key].metadata == meta
    }


def existing_collection(root: Path, state: dict):
    directory = root / state["version"]
    if not (directory / "chroma.sqlite3").is_file():
        return None
    client = chroma_client(directory)
    if state["collection_name"] not in [c.name for c in client.list_collections()]:
        return None
    return client.get_collection(state["collection_name"], embedding_function=None)


def verify_collection(collection, docs: dict) -> bool:
    """核对全量数据，再用每门课的一个已存向量测试带课程过滤的检索。"""
    if collection.count() != len(docs) or checked_ids(collection, docs) != docs.keys():
        return False
    samples = {doc.metadata["course_id"]: key for key, doc in docs.items()}
    for course, key in samples.items():
        vectors = collection.get(ids=[key], include=["embeddings"])["embeddings"]
        if vectors is None or len(vectors) != 1:
            return False
        result = collection.query(
            query_embeddings=vectors, where={"course_id": course}, n_results=1,
            include=["metadatas"],
        )
        if not result["ids"][0] or result["metadatas"][0][0]["course_id"] != course:
            return False
    return True


def embed_batch(embedding, texts: list[str], retries: int, interval: float):
    """统一限制请求频率，认证和参数错误直接交给调用者处理。"""
    for attempt in range(retries + 1):
        try:
            vectors = embedding.embed_documents(texts)
        except (RequestException, TimeoutError, ConnectionError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if attempt == retries or (status and status < 500 and status not in (408, 429)):
                raise
            delay = max(interval, min(2 ** attempt, 60))
            print(f"向量请求失败，{delay:g} 秒后重试 {attempt + 1}/{retries}", flush=True)
            time.sleep(delay)
            continue
        if len(vectors) != len(texts) or any(
            not v or len(v) != len(vectors[0]) or not all(map(math.isfinite, v)) for v in vectors
        ):
            raise ValueError("返回的向量数量、维度或数值异常")
        return vectors


def update_progress(state, counts):
    for book in state["textbooks"]:
        n = counts[book["book_id"]]
        book["written"] = n
        book["status"] = "complete" if n == book["chunk_count"] else (
            "building" if n else "pending"
        )
    state["written"] = sum(counts.values())


def build(plan, docs, *, rebuild=False, embedding=None):
    """同一时间只允许一个建库进程。测试时可以注入离线向量模型。"""
    root, manifest = store_paths()
    root.mkdir(parents=True, exist_ok=True)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    # 本项目的 NFS 上 SQLite 文件锁会长时间阻塞。
    if subprocess.check_output(["stat", "-f", "-c", "%T", str(root)], text=True).strip() == "nfs":
        raise RuntimeError("请将 COURSE_TUTOR_CHROMA_DIR 设为本机磁盘目录，避免 NFS 文件锁等待")
    with (root / ".build.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("另一个进程正在构建教材库") from None
        return build_locked(root, manifest, plan, docs, rebuild, embedding)


def build_locked(root, manifest, plan, docs, rebuild, embedding):
    pending = manifest.with_suffix(".pending.json")
    active = read_manifest(manifest)
    previous = read_manifest(pending)
    fingerprint = plan["fingerprint"]
    resume = (not rebuild and previous.get("fingerprint") == fingerprint
              and previous["version"] != active.get("version"))
    if not rebuild and not resume and active.get("fingerprint") == fingerprint:
        current = existing_collection(root, active)
        if current is not None and verify_collection(current, docs):
            print(f"当前教材库已校验，共 {len(docs)} 块，跳过向量化")
            return active

    size = chroma_conf["batch_size"]
    interval = chroma_conf["request_interval"]
    retries = chroma_conf["max_retries"]
    if not isinstance(size, int) or not 1 <= size <= 10:
        raise ValueError("请将 DashScope 批次大小 batch_size 设为 1 至 10")
    if not isinstance(retries, int) or retries < 0 or not math.isfinite(interval) or interval < 0:
        raise ValueError("重试次数应为非负整数，请求间隔应为非负数")
    if embedding is None:
        if not os.getenv("DASHSCOPE_API_KEY"):
            raise RuntimeError("请先设置 DASHSCOPE_API_KEY，或使用 --dry-run 预演")
        from langchain_community.embeddings import DashScopeEmbeddings

        embedding = DashScopeEmbeddings(model=plan["embedding_model"], max_retries=1)

    collection = existing_collection(root, previous) if resume else None
    if collection is None:
        version = uuid4().hex
        collection = chroma_client(root / version).create_collection(
            name=plan["collection_name"], embedding_function=None
        )
    else:
        version = previous["version"]
    state = dict(plan, version=version, status="building", batch_size=size,
                 textbooks=[book.copy() for book in plan["textbooks"]])
    done = checked_ids(collection, docs)
    counts = Counter(docs[key].metadata["book_id"] for key in done)
    todo = [key for key in docs if key not in done]
    update_progress(state, counts)
    write_manifest(pending, state)
    print(f"已核对 {len(done)}/{len(docs)} 块，待写入 {len(todo)} 块", flush=True)
    ids = []
    try:
        for start in range(0, len(todo), size):
            ids = todo[start:start + size]
            texts = [docs[key].page_content for key in ids]
            metadata = [docs[key].metadata for key in ids]
            if start:
                time.sleep(interval)
            vectors = embed_batch(embedding, texts, retries, interval)
            collection.upsert(ids=ids, documents=texts, metadatas=metadata, embeddings=vectors)
            counts.update(meta["book_id"] for meta in metadata)
            update_progress(state, counts)
            write_manifest(pending, state)
            print(f"已写入 {state['written']}/{len(docs)} 块", flush=True)

        ids = []
        if not verify_collection(collection, docs):
            raise ValueError("Chroma 入库数据或分课程检索校验失败")
        state["status"] = "complete"
        write_manifest(root / version / "build_manifest.json", state)
        write_manifest(manifest, state)
    except (Exception, KeyboardInterrupt) as exc:
        state.update(status="failed", failed_batch=ids, error_type=type(exc).__name__)
        write_manifest(pending, state)
        print(f"建库未完成，已保存进度到 {pending}，再次运行可继续")
        raise

    pending.unlink(missing_ok=True)
    print(f"已校验并发布 {len(docs)} 块，构建记录位于 {manifest}")
    return state


def main():
    parser = argparse.ArgumentParser(description="分批构建两门课程共用的 Chroma 教材库")
    parser.add_argument("--dry-run", action="store_true", help="仅检查教材及分块，不调用模型或写库")
    parser.add_argument("--rebuild", action="store_true", help="放弃续建，强制在新目录构建")
    args = parser.parse_args()
    plan, docs = prepare_build()
    for book in plan["textbooks"]:
        print(f"{book['course_id']} {book['book_name']} 共 {book['page_count']} 页、{book['chunk_count']} 块")
    print(f"共 {len(docs)} 块，模型 {plan['embedding_model']}，目录 {store_paths()[0]}")
    if not args.dry_run:
        build(plan, docs, rebuild=args.rebuild)


if __name__ == "__main__":
    main()
