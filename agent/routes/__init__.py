"""将 AgentService 的问答 RPC 连接到问答适配函数，并由装配根注入知识库客户端。"""

from contextlib import aclosing

from agent_proto import agent_pb2_grpc


class AgentService(agent_pb2_grpc.AgentServiceServicer):
    def __init__(self, *, knowledge_store=None, knowledge_store_factory=None):
        self._knowledge_store = knowledge_store
        self._knowledge_store_factory = knowledge_store_factory

    def _resolve_knowledge_store(self):
        if self._knowledge_store is not None:
            return self._knowledge_store
        if self._knowledge_store_factory is not None:
            return self._knowledge_store_factory()
        return None

    async def ChatCompletion(self, request, context):
        # 延迟导入让仅使用轻量接口时不引入问答模型依赖。
        from routes import file_extraction_agent

        async with aclosing(
            file_extraction_agent.create_chat_completion(
                request,
                context,
                knowledge_store=self._resolve_knowledge_store(),
            )
        ) as stream:
            async for event in stream:
                yield event

    async def GenerateTitle(self, request, context):
        from routes import file_extraction_agent

        return await file_extraction_agent.generate_title(request, context)
