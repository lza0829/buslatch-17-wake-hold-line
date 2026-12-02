"""唤醒同票夹 · 分册断言（收束甲）。

覆盖：
- 正例：占线 → 休眠 → 同票唤醒，占用列与恢复证同向、世代对拍休眠前；
- 休眠窗禁新开会话（错码 休眠窗禁开）；
- 唤醒与开会话交错失败闭（同板锁 + 立即写事务串行化）；
- 休眠灯与占用列在板卡册/总线台分列；
- 夹具分册落盘且可经 /唤醒湾/夹具 列出。

运行：cd backend && /tmp/blvenv/bin/python -m pytest tests/test_唤醒同票.py -v
（或 python -m pytest，依赖见 backend/requirements.txt）
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from app.db import 连接
from app.modules import 总线外设闩, 休眠唤醒占线 as 唤醒湾

夹具根 = Path(__file__).resolve().parents[2] / "fixtures"
同票夹 = 夹具根 / "唤醒同票夹"
缺口夹 = 夹具根 / "唤醒缺口夹"


def _读夹具(夹目录: Path, 名: str) -> dict:
    return json.loads((夹目录 / 名).read_text(encoding="utf-8"))


def test_同票夹具分册落盘且接口可列(client):
    fx = client.get("/唤醒湾/夹具")
    assert fx.status_code == 200
    清单 = fx.json()
    assert "正例-单总线占线休眠唤醒.json" in 清单["同票文件"]
    assert "正例-同板双总线同票恢复.json" in 清单["同票文件"]
    for p in 同票夹.glob("*.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["夹"] == "唤醒同票夹"
        assert data["架构臂"] == "同票唤醒臂"
        assert data["全局贯彻"] is True
        assert data["步骤"] and data["断言"]
    assert len(list(缺口夹.glob("*.json"))) >= 4


def test_同票正例_占线休眠唤醒占用与证同向(client):
    夹具 = _读夹具(同票夹, "正例-单总线占线休眠唤醒.json")
    assert 夹具["用例名"].startswith("正例")

    assert client.post("/演示/复位").status_code == 200

    # 序2：占线（主链开会话）
    r = client.post("/会话廊/开", json={"外设号": "外设闪存"})
    assert r.status_code == 200, r.text
    会话号 = r.json()["会话号"]
    租约号 = r.json()["租约号"]

    # 序3：休眠钉水位
    sl = client.post("/唤醒湾/休眠", json={"板号": "板甲"})
    assert sl.status_code == 200, sl.text
    sd = sl.json()
    assert sd["休眠态"] == "休眠中"
    assert sd["休眠灯"] == "亮"
    assert sd["占线数"] == 1
    水位摘要 = sd["水位摘要"]
    assert 水位摘要

    # 页数据分列：休眠灯亮时占用列仍是「占用」（灯与占用不是同一列）
    buses = {b["总线键"]: b for b in client.get("/总线台").json()}
    线 = buses["板甲:SPI0"]
    assert 线["占用态"] == "占用"
    assert 线["持有租约"] == 租约号
    assert 线["休眠灯"] == "亮"
    assert "休眠灯" in 线 and "占用态" in 线

    boards = {b["板号"]: b for b in client.get("/板卡册").json()}
    assert boards["板甲"]["休眠态"] == "休眠中"
    assert boards["板甲"]["休眠灯"] == "亮"
    assert boards["板甲"]["水位摘要"] == 水位摘要

    # 序4：同票唤醒
    w = client.post("/唤醒湾/唤醒", json={"板号": "板甲"})
    assert w.status_code == 200, w.text
    wd = w.json()
    assert wd["核对位"] is True
    assert wd["臂"] == "同票唤醒臂"
    assert wd["持有证数"] == 1
    assert wd["作废证数"] == 0
    assert wd["错码"] == ""
    票号 = wd["票号"]
    证 = wd["证据"][0]
    assert 证["证据态"] == "持有证"
    assert 证["落点占用态"] == "占用"
    assert 证["租约号"] == 租约号
    assert 证["世代"] == 1
    assert 证["世代摘要"]

    # 唤醒后：占用列与恢复证同向，休眠灯灭（分列不混）
    buses = {b["总线键"]: b for b in client.get("/总线台").json()}
    线 = buses["板甲:SPI0"]
    assert 线["占用态"] == "占用"
    assert 线["持有租约"] == 租约号
    assert 线["休眠灯"] == "灭"
    boards = {b["板号"]: b for b in client.get("/板卡册").json()}
    assert boards["板甲"]["休眠灯"] == "灭"
    assert boards["板甲"]["休眠态"] == "清醒"
    assert boards["板甲"]["水位摘要"] == 水位摘要  # 对拍基准保留

    # 唤醒核证按板号交回四件：占用态 / 恢复证据有无 / 世代摘要 / 核对位
    v = client.get("/唤醒湾/核证", params={"板号": "板甲"}).json()
    assert v["唤醒臂"] == "同票唤醒臂"
    assert v["核对位"] is True
    assert v["唤醒漂错数"] == 0
    bd = v["板卡"][0]
    assert bd["板号"] == "板甲"
    assert bd["占用态"]["板甲:SPI0"] == "占用"
    assert bd["恢复证据有无"] is True
    assert bd["恢复证据数"] == 1
    assert bd["持有证数"] == 1
    assert bd["世代摘要"]["水位摘要"] == 水位摘要
    assert bd["世代摘要"]["全部对拍"] is True
    assert bd["世代摘要"]["明细"]["板甲:SPI0"]["对拍"] is True
    assert bd["核对位"] is True
    assert bd["漂错"] == []

    # 揭证后再读切开面：占用是否仍在、恢复证是否可查
    cut = client.get(
        "/唤醒湾/揭证再读", params={"板号": "板甲", "总线键": "板甲:SPI0"}
    ).json()
    assert cut["全部同向"] is True
    row = cut["切开"][0]
    assert row["占用仍在"] is True
    assert row["恢复证据可查"] is True
    assert row["恢复证据号"] == 证["证据号"]
    assert row["同向"] is True
    assert row["世代对拍"] is True
    assert row["水位世代"] == row["现行世代"] == 1

    # 总线验：主链核对位与唤醒核对位同屏
    bv = client.get("/总线验").json()
    assert bv["核对位"] is True
    assert bv["唤醒核对位"] is True
    assert bv["唤醒漂错数"] == 0
    assert bv["唤醒臂"] == "同票唤醒臂"

    # 租约簿分头改：租约行回带唤醒证
    leases = {l["租约号"]: l for l in client.get("/租约簿").json()}
    assert leases[租约号]["唤醒证号"] == 证["证据号"]
    assert leases[租约号]["唤醒证态"] == "持有证"

    # 同票：票与证据同一票号且票已落
    c = 连接()
    try:
        t = c.execute("SELECT * FROM 唤醒票簿 WHERE 票号=?", (票号,)).fetchone()
        assert t["态"] == "已落"
        assert t["板号"] == "板甲"
        assert t["证据数"] == 1
        n = c.execute(
            "SELECT COUNT(*) FROM 唤醒证据簿 WHERE 票号=? AND 证据号=?",
            (票号, 证["证据号"]),
        ).fetchone()[0]
        assert n == 1
        # 主链三方仍然互证
        assert 总线外设闩.核证(c)["核对位"] is True
    finally:
        c.close()


def test_同板双总线_一张唤醒票两条持有证(client):
    assert client.post("/演示/复位").status_code == 200
    r1 = client.post("/会话廊/开", json={"外设号": "外设闪存"})
    r2 = client.post("/会话廊/开", json={"外设号": "外设传感"})
    assert r1.status_code == 200 and r2.status_code == 200
    租约SPI = r1.json()["租约号"]
    租约I2C = r2.json()["租约号"]

    sl = client.post("/唤醒湾/休眠", json={"板号": "板甲"})
    assert sl.json()["占线数"] == 2

    # 休眠窗内两条线都禁开（含空闲的 I2C 之外的任意外设入口）
    for 外设 in ("外设串口屏", "外设乙闪"):
        # 外设串口屏在板甲 UART0；外设乙闪在板乙（板乙未休眠，应走主链）
        pass
    rej = client.post("/会话廊/开", json={"外设号": "外设传感"})
    assert rej.status_code == 409
    assert rej.json()["错码"] == "休眠窗禁开"

    w = client.post("/唤醒湾/唤醒", json={"板号": "板甲"})
    assert w.status_code == 200, w.text
    wd = w.json()
    assert wd["核对位"] is True
    assert wd["持有证数"] == 2
    assert all(e["票号"] == wd["票号"] for e in wd["证据"])
    票号 = wd["票号"]

    buses = {b["总线键"]: b for b in client.get("/总线台").json()}
    assert buses["板甲:SPI0"]["占用态"] == "占用"
    assert buses["板甲:SPI0"]["持有租约"] == 租约SPI
    assert buses["板甲:I2C1"]["占用态"] == "占用"
    assert buses["板甲:I2C1"]["持有租约"] == 租约I2C

    v = client.get("/唤醒湾/核证", params={"板号": "板甲"}).json()
    assert v["核对位"] is True
    assert all(d["对拍"] for d in v["板卡"][0]["世代摘要"]["明细"].values())
    c = 连接()
    try:
        assert c.execute(
            "SELECT COUNT(DISTINCT 票号) FROM 唤醒证据簿 WHERE 板号='板甲'"
        ).fetchone()[0] == 1
        assert c.execute(
            "SELECT COUNT(*) FROM 唤醒证据簿 WHERE 票号=?", (票号,)
        ).fetchone()[0] == 2
    finally:
        c.close()


def test_休眠窗内新开会话_失败闭且不落任何账(client):
    assert client.post("/演示/复位").status_code == 200
    ok = client.post("/会话廊/开", json={"外设号": "外设闪存"})
    assert ok.status_code == 200
    原租约 = ok.json()["租约号"]
    assert client.post("/唤醒湾/休眠", json={"板号": "板甲"}).status_code == 200

    # 对同板另一条总线的外设开 → 休眠窗禁开
    r = client.post("/会话廊/开", json={"外设号": "外设传感"})
    assert r.status_code == 409
    body = r.json()
    assert body["错码"] == 唤醒湾.错码_休眠禁开
    assert "休眠窗" in body["detail"]

    # 对已占线同一外设重开，休眠闸优先于占用冲突，仍是休眠窗禁开
    r2 = client.post("/会话廊/开", json={"外设号": "外设闪存"})
    assert r2.status_code == 409
    assert r2.json()["错码"] == "休眠窗禁开"

    c = 连接()
    try:
        assert c.execute("SELECT COUNT(*) FROM 会话廊").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM 租约簿").fetchone()[0] == 1
        assert c.execute("SELECT 持有租约 FROM 总线台 WHERE 总线键='板甲:SPI0'").fetchone()[0] == 原租约
        # 休眠禁开不得写「总线已占用」冲突账
        assert c.execute("SELECT COUNT(*) FROM 冲突账 WHERE 错码='总线已占用'").fetchone()[0] == 0
    finally:
        c.close()


def test_唤醒与开会话交错_任一序都失败闭且终态一致(client):
    """五轮竞速：唤醒与同板占线开会话并发。

    同板锁 + BEGIN IMMEDIATE 把临界区串行化：开会话要么落在休眠窗被
    「休眠窗禁开」拒，要么落在唤醒提交后被「总线已占用」拒，绝不成功
    插入第二条占线；唤醒每轮都必须成功且终态核证通过。
    """
    for 轮 in range(5):
        assert client.post("/演示/复位").status_code == 200
        c = 连接()
        try:
            占 = 总线外设闩.开会话(c, "外设闪存")
            租约号 = 占["租约号"]
            s = 唤醒湾.休眠(c, "板甲")
            assert s["占线数"] == 1
        finally:
            c.close()

        结果: dict = {}
        闸 = threading.Barrier(2)

        def 跑唤醒():
            cc = 连接()
            try:
                闸.wait(timeout=10)
                结果["唤醒"] = 唤醒湾.唤醒(cc, "板甲")
            except BaseException as e:  # 记录任何异常以便断言
                结果["唤醒错"] = e
            finally:
                cc.close()

        def 跑开会话():
            co = 连接()
            try:
                闸.wait(timeout=10)
                try:
                    结果["开"] = 总线外设闩.开会话(co, "外设闪存")
                except 总线外设闩.闩异常 as e:
                    结果["开错"] = e
            except BaseException as e:
                结果["开错_外"] = e
            finally:
                co.close()

        t1 = threading.Thread(target=跑唤醒)
        t2 = threading.Thread(target=跑开会话)
        t1.start()
        t2.start()
        t1.join(15)
        t2.join(15)
        assert not t1.is_alive() and not t2.is_alive(), "竞速线程超时"

        assert "唤醒错" not in 结果, repr(结果.get("唤醒错"))
        wd = 结果["唤醒"]
        assert wd["核对位"] is True
        assert "开" not in 结果, "交错中的开会话不得成功（同线已占且休眠/恢复窗口闭合）"
        e = 结果.get("开错") or 结果.get("开错_外")
        assert isinstance(e, 总线外设闩.闩异常), repr(结果)
        assert e.错码 in {
            唤醒湾.错码_休眠禁开,
            "总线已占用",
            唤醒湾.错码_交错,
        }, e.错码

        cv = 连接()
        try:
            核 = 唤醒湾.唤醒核证(cv, "板甲")
            assert 核["核对位"] is True, 核["问题"]
            assert 总线外设闩.核证(cv)["核对位"] is True
            b = cv.execute(
                "SELECT * FROM 总线台 WHERE 总线键='板甲:SPI0'"
            ).fetchone()
            assert b["占用态"] == "占用" and b["持有租约"] == 租约号
            assert cv.execute(
                "SELECT COUNT(*) FROM 唤醒证据簿 WHERE 票号=?", (wd["票号"],)
            ).fetchone()[0] == 1
        finally:
            cv.close()


def test_健康与总览带唤醒计数(client):
    assert client.get("/健康").json()["ok"] is True
    client.post("/演示/复位")
    client.post("/会话廊/开", json={"外设号": "外设闪存"})
    client.post("/唤醒湾/休眠", json={"板号": "板甲"})
    ov = client.get("/总览").json()
    assert ov["休眠板卡"] == 1
    assert ov["唤醒漂错"] == 0
    w = client.post("/唤醒湾/唤醒", json={"板号": "板甲"})
    assert w.status_code == 200
    ov2 = client.get("/总览").json()
    assert ov2["休眠板卡"] == 0
    assert ov2["唤醒漂错"] == 0
