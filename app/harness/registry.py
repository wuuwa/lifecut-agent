class AgentRegistry:
    def __init__(self):
        # 私有字典，存放 {智能体名字: 智能体实例对象}
        self._agents = {}

    def register(self, agent):
        """注册一个智能体，名字重复则抛异常"""
        agent_name = agent.name
        if agent_name in self._agents:
            raise ValueError(f"智能体 {agent_name} 已经注册过了，不能重复注册")
        self._agents[agent_name] = agent

    def get(self, name):
        """根据名字获取智能体，不存在则抛KeyError"""
        if name not in self._agents:
            raise KeyError(f"找不到名称为 {name} 的智能体")
        return self._agents[name]

    def list_agents(self):
        """返回所有已注册智能体名称列表"""
        return list(self._agents.keys())