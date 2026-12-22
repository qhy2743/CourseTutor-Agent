from functools import cached_property

from langchain_core.documents import Document
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate

from rag.vector_store import VectorStoreService
from utils.prompt_loader import load_rag_prompts
from utils.config_handler import chroma_conf


class RagSummarizeService:
    """教材内容检索和回答生成"""

    def __init__(self):
        # 初始化 Chroma 向量数据库
        self.vector_store = VectorStoreService().vector_store

    @cached_property
    def chain(self):
        """首次生成回答时初始化回答生成链"""
        return self._init_chain()

    def _init_chain(self):
        """构建 LangChain 回答生成链"""
        from model.factory import chat_model
        prompt_text = load_rag_prompts()
        prompt_template = PromptTemplate.from_template( prompt_text )
        return prompt_template | chat_model | StrOutputParser() #将学生问题和教材原文组合成提示词，大模型生成回答，并将其转换为普通字符串

    def retrieve_textbook(self, query: str,  course_id: str, k: int = chroma_conf["k"] ) -> list[Document]:
        """根据学生问题和课程编号检索教材"""
        # 1. 检查问题是否为空
        if not query.strip():
            raise ValueError("检索问题不能为空")
        # 2. 检查课程编号
        if course_id not in ("C001", "C002"):
            raise ValueError("课程编号不存在")
        # 3. 检查返回数量
        if k <= 0:
            raise ValueError("检索数量必须大于0")
        # 4. 按照课程进行向量相似度检索
        documents = self.vector_store.similarity_search( query=query, k=k, filter={  "course_id": course_id } )
        return documents

    @staticmethod
    def format_results(documents: list[Document] ) -> list[dict]:
        """将检索结果整理为结构化数据"""
        results = []
        for doc in documents:
            metadata = doc.metadata
            results.append({
                "course_id": metadata["course_id"],
                "course_name": metadata["course_name"],
                "book_id": metadata["book_id"],
                "book_name": metadata["book_name"],
                "pdf_page": metadata["pdf_page"],
                "chapter": metadata.get("chapter", ""),
                "section": metadata.get("section", ""),
                "subsection": metadata.get("subsection", ""),
                "content_type": metadata.get("content_type", ""),
                "chunk_id": metadata["chunk_id"],
                "content": doc.page_content
            })
        return results

    def rag_summarize(self,query: str, course_id: str | None = None,  k: int = chroma_conf["k"] ) -> str:
        """检索教材并生成回答"""
        if not course_id:
            return "请先选择数据结构或操作系统课程。"
        # 1. 检索教材
        documents = self.retrieve_textbook( query=query,  course_id=course_id,  k=k  )
        # 2. 判断是否有检索结果
        if not documents:
            return "当前教材中没有找到相关内容。"
        # 3. 拼接参考资料
        context = ""
        for index, doc in enumerate(documents, start=1):
            metadata = doc.metadata
            path = " / ".join(metadata[k] for k in ("chapter", "section", "subsection") if metadata.get(k))
            context += (
                f"【参考资料{index}】\n"
                f"教材名称：{metadata['book_name']}\n"
                f"教材章节：{path or '未标注'}\n"
                f"PDF页码：{metadata['pdf_page']}\n"
                f"教材内容：{doc.page_content}\n\n"
            )

        # 4. 调用对话模型生成回答
        return self.chain.invoke({ "input": query, "context": context})


if __name__ == "__main__":
    rag = RagSummarizeService()
    documents = rag.retrieve_textbook( query="什么是邻接表", course_id="C001", k=5 )
    results = rag.format_results(documents)
    for result in results:
        print("-" * 60)
        print("教材名称：", result["book_name"])
        print("PDF页码：", result["pdf_page"])
        print("教材章节：", result["chapter"], result["section"], result["subsection"])
        print("文本块编号：", result["chunk_id"])
        print("教材内容：", result["content"])
