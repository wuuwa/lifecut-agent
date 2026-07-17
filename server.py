from app.api import create_app
from app.bootstrap import build_container

# 一次性组装全量依赖
container = build_container()
# 注入真实业务服务，生成FastAPI应用
app = create_app(container.service)
