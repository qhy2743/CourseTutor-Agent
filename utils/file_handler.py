import os,hashlib
from pathlib import Path
from utils.logger_handler import logger

from langchain_core.documents import Document
from langchain_community.document_loaders import PyPDFLoader


def get_file_md5_hex(filepath:str):         
    #计算文件摘要，判断文件是否发生变化

    if not os.path.exists(filepath):
        logger.error(f"[MD5计算]文件{filepath}不存在")
        return
    if not os.path.isfile(filepath):
        logger.error(f"[MD5计算]路径{filepath}不是文件")
        return

    md5_obj = hashlib.md5()
    chunk_size=4096     # 4KB分片，避免文件过大爆内存
    try:
            with open(filepath, "rb")as f:  # 必须二进制读取
                while chunk:=f.read(chunk_size):
                    md5_obj.update(chunk)

            md5_hex=md5_obj.hexdigest()
            return md5_hex
    except Exception as  e:
        logger.error(f"计算文件{filepath}md5失败，{str(e)}")
        return None


def load_textbook(filepath: str, book_info: dict) -> list[Document]:
    """逐页读取教材 PDF，保留原始文本、来源和从 0 开始的 page。

    book_info 必填 course_id、book_id、book_name，可选 course_name、author。
    pdf_page 是从 1 开始的 PDF 页序。空白页跳过并记录，读取失败时抛出异常，
    避免将不完整的教材当作成功读取的结果。
    """
    path = Path(filepath)
    if not path.is_file():
        raise FileNotFoundError(f"找不到教材文件：{path}")
    if path.suffix.lower() != ".pdf":
        raise ValueError(f"教材必须是 PDF 文件：{path}")
    if not isinstance(book_info, dict):
        raise TypeError("book_info 必须是字典")

    metadata = {}
    for key in ("course_id", "book_id", "book_name", "course_name", "author"):
        if key in ("course_name", "author") and key not in book_info:
            continue
        value = book_info.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"教材信息 {key} 必须是非空字符串")
        metadata[key] = value.strip()

    documents = []
    pdf_page = 1
    try:
        for doc in PyPDFLoader(str(path)).lazy_load():
            pdf_page = doc.metadata["page"] + 1
            if doc.page_content.strip():
                doc.metadata.update(metadata, pdf_page=pdf_page)
                documents.append(doc)
            else:
                logger.warning("教材 %s 的 PDF 第 %d 页没有有效文字，已跳过", path, pdf_page)
            pdf_page += 1
    except Exception:
        logger.exception("读取教材 %s 失败，当前 PDF 页序为 %d", path, pdf_page)
        raise

    if not documents:
        raise ValueError(f"教材没有可提取的文字，请检查 OCR 文字层：{path}")
    return documents


