from pathlib import Path
from rag.vector_store import VectorStoreService as RetrievalService
from rag.section_splitter import HeadingTracker, load_profiles
from rag.chunk_quality import check_span, quality_report

import yaml

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from utils.config_handler import chroma_conf
from utils.path_tool import get_abs_path
from utils.file_handler import load_textbook
from utils.text_cleaner import clean_textbook_pages
from utils.logger_handler import logger
import json

'''文本分块，以json格式存储分块后的'''

class VectorStoreService(RetrievalService):

    def __init__(self):

        self.profiles = load_profiles()
        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size=chroma_conf["chunk_size"],
            chunk_overlap=chroma_conf["chunk_overlap"],
            separators=chroma_conf["separators"],
            length_function=len,
        )

    def load_textbook_config(self) -> list[dict]:
        # 读取教材配置文件
        config_path = get_abs_path("config/textbook.yaml")
        with open(config_path, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f)
        if not isinstance(config, dict):
            raise ValueError("教材配置文件格式错误")
        textbooks = config.get("textbooks")
        if not isinstance(textbooks, list) or not textbooks:
            raise ValueError("没有找到有效的教材配置")
        return textbooks
    
    def load_and_clean_textbook(self,book_info: dict) -> list[Document]:
        # 读取一本教材并清洗文本
        # 1. 获取教材所在目录
        data_dir = Path(get_abs_path(chroma_conf["data_path"]))
        # 2. 拼接完整文件路径
        filepath = data_dir / book_info["filename"]
        logger.info(f"开始读取教材：{book_info['book_name']}")
        # 3. 调用已有的教材读取函数
        documents = load_textbook(str(filepath),book_info)
        # 4. 为加载时跳过的空白页保留位置，避免推断页脚时页序错位。
        max_page = max(doc.metadata["pdf_page"] for doc in documents)
        raw_texts = [""] * max_page
        for doc in documents:
            raw_texts[doc.metadata["pdf_page"] - 1] = doc.page_content

        # 5. 按原始 PDF 页序清洗整本教材。
        cleaned_texts = clean_textbook_pages(raw_texts)
        if len(cleaned_texts) != len(raw_texts):
            raise ValueError("清洗前后页面数量不一致")

        # 6. 只取回已加载页面的清洗结果，空白占位页不参与分块。
        cleaned_documents = []
        for doc in documents:
            text = cleaned_texts[doc.metadata["pdf_page"] - 1]
            if not text.strip():
                logger.warning(f"{book_info['book_name']} " f"第 {doc.metadata['pdf_page']} 页清洗后为空")
                continue
            cleaned_documents.append(Document(page_content=text,metadata=doc.metadata.copy()))
        if not cleaned_documents:
            raise ValueError("教材清洗后没有有效内容")
        logger.info(f"教材清洗完成：{book_info['book_name']}，"f"有效页面数：{len(cleaned_documents)}")
        return cleaned_documents

    def split_textbook(self, documents: list[Document]) -> list[Document]:
        """按章节边界切开每页；递归切分及重叠仅在同一段内生效。"""
        all_chunks = []
        if not documents:
            return all_chunks
        book_id = documents[0].metadata["book_id"]
        profile = self.profiles.get(book_id)
        # 仅在完整教材上应用本版页码规则，避免将单独传入的样例页判成目录。
        if profile and documents[0].metadata["pdf_page"] == 1:
            pages = {d.metadata["pdf_page"]: d.page_content for d in documents}
            if max(pages) < profile["back_matter"]:
                profile = None
            elif any(not pages.get(p, "").lstrip().startswith("第") for p in profile["chapters"]):
                raise ValueError(f"{book_id} 章首页与配置不一致，请核对 textbook_headings.yaml")
        tracker = HeadingTracker(profile)
        previous_page = 0
        for doc in documents:
            pdf_page = doc.metadata["pdf_page"]
            if doc.metadata["book_id"] != book_id or pdf_page <= previous_page:
                raise ValueError("请按 PDF 页序传入同一本书的文档")
            previous_page = pdf_page
            spans = tracker.split_page(pdf_page, doc.page_content)
            location = f"{book_id} 第 {pdf_page} 页"
            if "".join(text for text, _ in spans) != doc.page_content:
                raise ValueError(f"{location} 章节分段未保留原文")
            chunk_index = 0
            for text, heading in spans:
                section = Document(page_content=text, metadata={**doc.metadata, **heading})
                chunks = self.splitter.split_documents([section])
                check_span(text, chunks, chroma_conf["chunk_size"], location)
                for chunk in chunks:
                    chunk.metadata.update(
                        chunk_index=chunk_index,
                        chunk_id=f"{book_id}_P{pdf_page:04d}_C{chunk_index:03d}",
                        chunk_length=len(chunk.page_content),
                    )
                    all_chunks.append(chunk)
                    chunk_index += 1
        logger.info("文本分块完成，共生成 %d 个文本块", len(all_chunks))
        return all_chunks

    def prepare_chunks(self) -> list[Document]:
        """读取、清洗并分块全部教材。"""
        # 1. 获取所有教材的配置
        textbooks = self.load_textbook_config()
        # 2. 检查教材编号是否重复
        book_ids = [book["book_id"] for book in textbooks]
        if len(book_ids) != len(set(book_ids)):
            raise ValueError("教材 book_id 存在重复")
        all_chunks = []
        # 3. 遍历所有教材
        for book_info in textbooks:            
            documents = self.load_and_clean_textbook(book_info)# 读取和清洗            
            chunks = self.split_textbook(documents)
            if not chunks:
                raise ValueError( f"{book_info['book_name']} 未生成有效文本块" )
            all_chunks.extend(chunks)
        # 4. 检查文本块编号
        chunk_ids = [ chunk.metadata["chunk_id"] for chunk in all_chunks]
        if len(chunk_ids) != len(set(chunk_ids)):
            raise ValueError("存在重复的 chunk_id")
        # 5. 检查文本块长度
        for chunk in all_chunks:
            if len(chunk.page_content) > chroma_conf["chunk_size"]:
                raise ValueError( f"文本块超出长度限制：" f"{chunk.metadata['chunk_id']}")
        logger.info(    f"全部教材处理完成，共生成 {len(all_chunks)} 个文本块"   )
        return all_chunks

    def save_chunks_to_jsonl(self,chunks: list[Document],output_path: str):
        """将文本块保存为 JSONL 文件，方便检查。"""
        
        path = Path(output_path)
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            for chunk in chunks:
                record = {
                    "page_content": chunk.page_content,
                    "metadata": chunk.metadata
                }
                f.write( json.dumps(record,ensure_ascii=False) + "\n")

def main() -> None:
    """读取并清洗配置中的全部教材，按页分块后保存为 JSONL。"""
    service = VectorStoreService()
    chunks = service.prepare_chunks()

    output_path = get_abs_path("data/processed/textbook_chunks.jsonl")
    service.save_chunks_to_jsonl(chunks, output_path)
    report_path = Path(output_path).with_name("chunk_quality.json")
    report_path.write_text(
        json.dumps(quality_report(chunks), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"质量报告保存至 {report_path}")

    lengths = [len(chunk.page_content) for chunk in chunks]
    print(f"已保存 {len(chunks)} 个文本块到 {output_path}")
    print(f"每块字符数最少 {min(lengths)}，最多 {max(lengths)}，平均 {sum(lengths) / len(lengths):.1f}")


if __name__ == "__main__":
    main()


