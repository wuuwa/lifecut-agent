import os
from pathlib import Path
from dotenv import load_dotenv
try:
    from openai import OpenAI
except ImportError:
    OpenAI = None


class LLMClient:
    def __init__(self):
        # 精准定位项目根目录.env
        env_file = Path(__file__).parent.parent.parent / ".env"
        load_dotenv(dotenv_path=env_file)

        self.api_key = os.getenv("OPENAI_API_KEY")
        self.base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        self.model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

        if self.api_key and OpenAI is not None:
            self.client = OpenAI(
                api_key=self.api_key,
                base_url=self.base_url
            )
        else:
            self.client = None



    def generate(self, system_prompt: str, user_prompt: str) -> str:
        # 无客户端直接返回模拟应答
        if self.client is None:
            return "这是一个基于当前用户资料生成的模拟建议。建议保持温和热量缺口，记录饮食，并逐步增加活动量。"

        # 正常调用OpenAI兼容接口
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.4,
        )
        content = response.choices[0].message.content
        return content if content is not None else ""





