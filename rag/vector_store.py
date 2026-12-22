"""教材检索入口。建库和查询使用相同的目录配置，只读取已发布的版本。"""

import json
import os
from functools import cached_property
from pathlib import Path

from utils.config_handler import chroma_conf, rag_conf
from utils.path_tool import get_abs_path


def store_paths() -> tuple[Path, Path]:
    """本地磁盘覆盖项同时迁移 Chroma 数据和构建记录。"""
    root = Path(get_abs_path(chroma_conf["persist_directory"]))
    manifest = Path(get_abs_path(chroma_conf["manifest_path"]))
    override = os.getenv("COURSE_TUTOR_CHROMA_DIR")
    if override:
        root = Path(override).expanduser().resolve()
        manifest = root / manifest.name
    return root, manifest


def read_manifest(path: Path) -> dict:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def chroma_client(directory: Path):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(
        path=str(directory), settings=Settings(anonymized_telemetry=False)
    )


def open_vector_store(embedding):
    """禁止查询时自动创建空集合，避免检索失败被误判为没有教材。"""
    from langchain_chroma import Chroma

    root, path = store_paths()
    active = read_manifest(path)
    if active.get("status") != "complete":
        raise FileNotFoundError(f"未找到已发布的教材库，请先运行 python -m rag.build_vector_db（{path}）")
    if (active["embedding_model"] != rag_conf["embedding_model_name"]
            or active["collection_name"] != chroma_conf["collection_name"]):
        raise ValueError("向量模型或集合名与当前教材库不一致，请重新建库")
    directory = root / active["version"]
    if not (directory / "chroma.sqlite3").is_file():
        raise FileNotFoundError(f"教材库文件缺失，请重新建库：{directory}")
    client = chroma_client(directory)
    collection = client.get_collection(active["collection_name"], embedding_function=None)
    if collection.count() != active["chunk_count"]:
        raise ValueError("教材库数量与构建记录不符，请重新建库")
    return Chroma(
        client=client,
        collection_name=active["collection_name"],
        embedding_function=embedding,
        create_collection_if_not_exists=False,
    )


class VectorStoreService:
    @cached_property
    def vector_store(self):
        from model.factory import embed_model

        return open_vector_store(embed_model)

    def get_retriever(self):
        return self.vector_store.as_retriever(search_kwargs={"k": chroma_conf["k"]})
