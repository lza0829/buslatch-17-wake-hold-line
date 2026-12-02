from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.db import 连接
from app.modules import 总线外设闩, 休眠唤醒占线 as 唤醒湾

api = APIRouter()


def 行(r):
    return dict(r) if r is not None else None


def 冲突响应(e: Exception) -> JSONResponse:
    """409 失败闭：body 同时带 detail、错码与漂项明细（如 唤醒占线漂）。"""
    错码 = getattr(e, "错码", "") or ""
    明细 = getattr(e, "明细", []) or []
    return JSONResponse(
        status_code=409,
        content={"detail": str(e), "错码": 错码, "明细": 明细},
    )


@api.get("/健康")
def 健康():
    return {"ok": True, "服务": "总线闩"}


@api.get("/总览")
def 总览():
    c = 连接()
    try:
        o = 总线外设闩.总览(c)
        o["休眠板卡"] = 唤醒湾.休眠板卡数(c)
        o["唤醒漂错"] = 唤醒湾.唤醒漂错数(c)
        return o
    finally:
        c.close()


@api.get("/空桩")
def 空桩列表():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 空桩 ORDER BY 名").fetchall()]
    c.close()
    return rows


@api.get("/板卡册")
def 列板卡():
    c = 连接()
    try:
        rows = [
            行(r)
            for r in c.execute(
                """
SELECT b.*,
       COALESCE(w.休眠态, '清醒') AS 休眠态,
       CASE WHEN w.休眠态 = '休眠中' THEN '亮' ELSE '灭' END AS 休眠灯,
       COALESCE(w.水位摘要, '') AS 水位摘要,
       COALESCE(w.唤醒票号, '') AS 唤醒票号
FROM 板卡册 b
LEFT JOIN 板卡休眠册 w ON w.板号 = b.板号
ORDER BY b.板号
"""
            ).fetchall()
        ]
        return rows
    finally:
        c.close()


@api.get("/总线台")
def 列总线():
    c = 连接()
    try:
        rows = [
            行(r)
            for r in c.execute(
                """
SELECT t.*,
       COALESCE(k.休眠态, '清醒') AS 板休眠态,
       CASE WHEN k.休眠态 = '休眠中' THEN '亮' ELSE '灭' END AS 休眠灯
FROM 总线台 t
LEFT JOIN 板卡休眠册 k ON k.板号 = t.板号
ORDER BY t.总线键
"""
            ).fetchall()
        ]
        return rows
    finally:
        c.close()


@api.get("/外设册")
def 列外设():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 外设册 ORDER BY 外设号").fetchall()]
    c.close()
    return rows


@api.get("/租约簿")
def 列租约():
    c = 连接()
    try:
        rows = [行(r) for r in c.execute("SELECT * FROM 租约簿 ORDER BY 开时 DESC").fetchall()]
        证映射: dict[str, dict] = {}
        for r in c.execute(
            "SELECT 租约号, 证据号, 证据态, 记时 FROM 唤醒证据簿 ORDER BY 记时, 证据号"
        ).fetchall():
            证映射[r["租约号"]] = dict(r)
        for row in rows:
            z = 证映射.get(row.get("租约号"))
            row["唤醒证号"] = z["证据号"] if z else ""
            row["唤醒证态"] = z["证据态"] if z else ""
        return rows
    finally:
        c.close()


@api.get("/会话廊")
def 列会话():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 会话廊 ORDER BY 开时 DESC, 会话号").fetchall()]
    c.close()
    return rows


@api.get("/冲突账")
def 列冲突():
    c = 连接()
    rows = [行(r) for r in c.execute("SELECT * FROM 冲突账 ORDER BY 记时 DESC").fetchall()]
    c.close()
    return rows


class 开会话入(BaseModel):
    外设号: str
    幂等键: str = ""


@api.post("/会话廊/开")
def 开会话(body: 开会话入):
    c = 连接()
    try:
        return 总线外设闩.开会话(c, body.外设号, body.幂等键)
    except 总线外设闩.闩异常 as e:
        return 冲突响应(e)
    finally:
        c.close()


class 关会话入(BaseModel):
    会话号: str


@api.post("/会话廊/关")
def 关会话(body: 关会话入):
    c = 连接()
    try:
        return 总线外设闩.关会话(c, body.会话号)
    except 总线外设闩.闩异常 as e:
        return 冲突响应(e)
    finally:
        c.close()


@api.post("/演示/复位")
def 演示复位():
    c = 连接()
    try:
        return 总线外设闩.演示复位(c)
    finally:
        c.close()


@api.post("/演示/占线")
def 演示占线():
    c = 连接()
    try:
        return 总线外设闩.演示占线(c)
    except 总线外设闩.闩异常 as e:
        return 冲突响应(e)
    finally:
        c.close()


@api.get("/总线验")
def 总线验():
    c = 连接()
    try:
        v = 总线外设闩.核证(c)
        唤醒核 = 唤醒湾.唤醒核证(c)
        v["唤醒核"] = 唤醒核
        v["唤醒核对位"] = 唤醒核["核对位"]
        v["唤醒漂错数"] = 唤醒核["唤醒漂错数"]
        v["唤醒臂"] = 唤醒核["唤醒臂"]
        return v
    finally:
        c.close()


# ---------------------------------------------------------------------------
# 唤醒湾（第十七题）：休眠 / 唤醒 / 核证 / 揭证再读 / 夹具分册
# 主路径用「唤醒湾」资源名；另挂「休眠唤醒占线」「唤醒核证」等同义别名，
# 便于按模块名或核证语汇的调用方命中同一套同票唤醒臂。
# ---------------------------------------------------------------------------

class 板号入(BaseModel):
    板号: str


@api.post("/唤醒湾/休眠")
@api.post("/休眠唤醒占线/休眠")
def 唤醒湾休眠(body: 板号入):
    c = 连接()
    try:
        return 唤醒湾.休眠(c, body.板号)
    except 唤醒湾.唤醒异常 as e:
        return 冲突响应(e)
    finally:
        c.close()


@api.post("/唤醒湾/唤醒")
@api.post("/休眠唤醒占线/唤醒")
def 唤醒湾唤醒(body: 板号入):
    c = 连接()
    try:
        return 唤醒湾.唤醒(c, body.板号)
    except 唤醒湾.唤醒异常 as e:
        return 冲突响应(e)
    finally:
        c.close()


@api.get("/唤醒湾/核证")
@api.get("/唤醒核证")
@api.get("/休眠唤醒占线/核证")
def 唤醒湾核证(板号: str = ""):
    c = 连接()
    try:
        return 唤醒湾.唤醒核证(c, 板号)
    finally:
        c.close()


@api.get("/唤醒湾/揭证再读")
@api.get("/揭证再读")
def 唤醒湾揭证再读(板号: str = "", 总线键: str = ""):
    c = 连接()
    try:
        return 唤醒湾.揭证再读视图(c, 板号, 总线键)
    finally:
        c.close()


@api.get("/唤醒湾/夹具")
def 唤醒湾夹具():
    return 唤醒湾.列出夹具()
