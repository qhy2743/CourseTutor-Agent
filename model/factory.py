from abc import ABC, abstractmethod
from functools import lru_cache
from typing import Optional
from langchain_core.embeddings import Embeddings
from langchain_community.chat_models.tongyi import BaseChatModel
from langchain_community.embeddings import DashScopeEmbeddings
from langchain_community.chat_models.tongyi import ChatTongyi
from utils.config_handler import rag_conf


class BaseModelFactory(ABC):
    @abstractmethod
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        pass


class ChatModelFactory(BaseModelFactory):
    def generator(self)->Optional[Embeddings | BaseChatModel]:
        return ChatTongyi(model=rag_conf["chat_model_name"])


class EmbeddingsFactory(BaseModelFactory):
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        return DashScopeEmbeddings(model=rag_conf["embedding_model_name"])


@lru_cache(maxsize=2)
def __getattr__(name):
    """保留原有导入方式，按需初始化对话模型或向量模型。"""
    if name == "chat_model":
        return ChatModelFactory().generator()
    if name == "embed_model":
        return EmbeddingsFactory().generator()
    raise AttributeError(name)
