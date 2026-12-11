"""供生产 WSGI 服务导入的应用。"""
from museum import create_app

app = create_app()
