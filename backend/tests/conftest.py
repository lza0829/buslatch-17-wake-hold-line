"""pytest 全局隔离：每个测试会话使用独立数据目录，避免污染仓库内 data/。

conftest 在收集测试模块之前导入，先于 ``app.db`` 读取 ``数据目录`` 环境变量。
"""
import os
import tempfile
from pathlib import Path

_临时数据目录 = Path(tempfile.mkdtemp(prefix="buslatch-pytest-"))
os.environ["数据目录"] = str(_临时数据目录)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c
