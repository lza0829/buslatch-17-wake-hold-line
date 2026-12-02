"""唤醒缺口夹 · 分册断言（收束乙）。

缺口唤醒臂只作为夹具备路描述存在；所有负例按已拍的**同票唤醒臂**收口：
- 揭证后再读发现无证 / 世代不符 → 整票回滚、板卡停在休眠前水位、
  落错码 唤醒占线漂（冲突账），接口 409 且响应带错码；
- 半截唤醒（证已落、占用未提交）→ 事务回滚，拉起仍休眠前，重试可成功；
- 休眠窗内正常关释 → 唤醒同票落「作废证」，有据拼回空闲（区别无证漂闲）；
- 唤醒故事与超时扫描作废无关。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.db import 连接
from app.modules import 总线外设闩, 休眠唤醒占线 as 唤醒湾

夹具根 = Path(__file__).resolve().parents[2] / "fixtures"
缺口夹 = 夹具根 / "唤醒缺口夹"
同票夹 = 夹具根 / "唤醒同票夹"


def _读夹具(名: str) -> dict:
    return json.loads((缺口夹 / 名).read_text(encoding="utf-8"))


def test_缺口夹具分册齐全且已拍同票收口(client):
    fx = client.get("/唤醒湾/夹具").json()
    for 名 in [
        "负例-揭证后再读无证漂闲.json",
        "负例-世代对拍不符.json",
        "负例-半截唤醒回滚水位.json",
        "缺口-显式作废证拼回空闲.json",
    ]:
        assert 名 in fx["缺口文件"], 名
    for p in 缺口夹.glob("*.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["已拍收口臂"] == "同票唤醒臂"
        assert data["全局贯彻"] == "同票唤醒臂"
    # 两条架构路夹具都在，但运行时只贯彻同票
    assert len(list(同票夹.glob("*.json"))) == 2


def test_缺口_无证漂闲_整拒并落唤醒占线漂错(client):
    夹具 = _读夹具("负例-揭证后再读无证漂闲.json")
    assert 夹具["期望收口"]["响应错码"] == "唤醒占线漂"

    assert client.post("/演示/复位").status_code == 200
    r = client.post("/会话廊/开", json={"外设号": "外设闪存"})
    assert r.status_code == 200
    会话号 = r.json()["会话号"]
    租约号 = r.json()["租约号"]

    sl = client.post("/唤醒湾/休眠", json={"板号": "板甲"})
    assert sl.status_code == 200
    水位摘要 = sl.json()["水位摘要"]

    # 注入：删除水位指向的租约持有证据（制造无证缺口）
    c = 连接()
    try:
        c.execute("DELETE FROM 租约簿 WHERE 租约号=?", (租约号,))
        c.commit()
    finally:
        c.close()

    # 唤醒必须失败闭：409 + 错码唤醒占线漂
    w = client.post("/唤醒湾/唤醒", json={"板号": "板甲"})
    assert w.status_code == 409, w.text
    body = w.json()
    assert body["错码"] == 唤醒湾.错码_唤醒漂
    assert "板甲:SPI0" in body["detail"]
    assert any(x["总线键"] == "板甲:SPI0" for x in body.get("明细", []))

    # 整票回滚：板仍休眠在休眠前水位；票/证均不可见
    c = 连接()
    try:
        st = c.execute("SELECT * FROM 板卡休眠册 WHERE 板号='板甲'").fetchone()
        assert st["休眠态"] == 唤醒湾.态_休眠中
        assert st["水位摘要"] == 水位摘要
        assert c.execute("SELECT COUNT(*) FROM 唤醒票簿 WHERE 板号='板甲' AND 态='已落'").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM 唤醒证据簿 WHERE 板号='板甲'").fetchone()[0] == 0
        # 占用列保持休眠前水位：仍是占用且钉原租约——没有被改成无证空闲
        b = c.execute("SELECT * FROM 总线台 WHERE 总线键='板甲:SPI0'").fetchone()
        assert b["占用态"] == "占用"
        assert b["持有租约"] == 租约号
        # 漂错审计独立落冲突账，错码同屏可查
        漂行 = c.execute(
            "SELECT * FROM 冲突账 WHERE 错码=? AND 总线键='板甲:SPI0'",
            (唤醒湾.错码_唤醒漂,),
        ).fetchall()
        assert len(漂行) >= 1
        assert 漂行[0]["胜出租约"] == 租约号
    finally:
        c.close()

    # 冲突账接口同样可见错码
    codes = [row["错码"] for row in client.get("/冲突账").json()]
    assert 唤醒湾.错码_唤醒漂 in codes

    # 揭证后再读切开面：占用仍在，但恢复证不可查、不同向 → 红
    cut = client.get(
        "/唤醒湾/揭证再读", params={"板号": "板甲", "总线键": "板甲:SPI0"}
    ).json()
    row = cut["切开"][0]
    assert row["占用仍在"] is True
    assert row["恢复证据可查"] is False
    assert row["恢复证据有无"] is False
    assert row["同向"] is False
    assert "无证" in row["结论"]

    # 唤醒核证核对位为假，且核对位与漂错同体
    v = client.get("/唤醒湾/核证", params={"板号": "板甲"}).json()
    assert v["核对位"] is False
    assert v["唤醒漂错数"] >= 1
    bd = v["板卡"][0]
    assert bd["核对位"] is False
    assert len(bd["漂错"]) >= 1
    assert bd["漂错"][0]["错码"] == "唤醒占线漂"

    # /总线验 同屏：主链核证也因悬挂租约失败，唤醒核对位失败 + 漂错数
    bv = client.get("/总线验").json()
    assert bv["唤醒核对位"] is False
    assert bv["唤醒漂错数"] >= 1
    assert any("唤醒占线漂" in p for p in bv["唤醒核"]["问题"])

    # 板卡仍处休眠窗：此时再开新会话依旧失败闭
    r = client.post("/会话廊/开", json={"外设号": "外设传感"})
    assert r.status_code == 409
    assert r.json()["错码"] == "休眠窗禁开"


def test_世代对拍休眠前不符_整拒(client):
    _读夹具("负例-世代对拍不符.json")
    assert client.post("/演示/复位").status_code == 200
    r = client.post("/会话廊/开", json={"外设号": "外设传感"})
    assert r.status_code == 200
    租约号 = r.json()["租约号"]

    sl = client.post("/唤醒湾/休眠", json={"板号": "板甲"})
    assert sl.status_code == 200
    摘要 = sl.json()["水位摘要"]
    水位世代 = 1

    c = 连接()
    try:
        c.execute("UPDATE 租约簿 SET 世代=99 WHERE 租约号=?", (租约号,))
        c.commit()
    finally:
        c.close()

    w = client.post("/唤醒湾/唤醒", json={"板号": "板甲"})
    assert w.status_code == 409
    assert w.json()["错码"] == "唤醒占线漂"

    c = 连接()
    try:
        st = c.execute("SELECT * FROM 板卡休眠册 WHERE 板号='板甲'").fetchone()
        assert st["休眠态"] == "休眠中"
        assert st["水位摘要"] == 摘要
        assert c.execute("SELECT COUNT(*) FROM 唤醒证据簿").fetchone()[0] == 0
        assert c.execute(
            "SELECT COUNT(*) FROM 冲突账 WHERE 错码=?", (唤醒湾.错码_唤醒漂,)
        ).fetchone()[0] >= 1
    finally:
        c.close()

    cut = client.get(
        "/唤醒湾/揭证再读", params={"板号": "板甲", "总线键": "板甲:I2C1"}
    ).json()
    row = cut["切开"][0]
    assert row["水位世代"] == 水位世代
    assert row["现行世代"] == 99
    assert row["世代对拍"] is False
    assert row["同向"] is False

    v = client.get("/唤醒湾/核证", params={"板号": "板甲"}).json()
    assert v["核对位"] is False
    assert v["板卡"][0]["世代摘要"]["全部对拍"] is False


def test_半截唤醒回滚到休眠前水位_重试成功(client):
    夹具 = _读夹具("负例-半截唤醒回滚水位.json")
    assert 夹具["期望收口"]["回滚到休眠前水位"] is True

    assert client.post("/演示/复位").status_code == 200
    r = client.post("/会话廊/开", json={"外设号": "外设闪存"})
    assert r.status_code == 200
    租约号 = r.json()["租约号"]
    sl = client.post("/唤醒湾/休眠", json={"板号": "板甲"})
    assert sl.status_code == 200
    摘要 = sl.json()["水位摘要"]

    # 直调内核并注入「恢复证已落、占用未提交」的半截故障
    c = 连接()
    try:
        with pytest.raises(唤醒湾.唤醒撕裂) as ei:
            唤醒湾.唤醒(c, "板甲", 撕裂点="证据后")
        assert ei.value.错码 == "半截唤醒回滚"
    finally:
        c.close()

    # 半截拉起仍休眠前：板态、水位摘要、票、证全部回到休眠前
    c = 连接()
    try:
        st = c.execute("SELECT * FROM 板卡休眠册 WHERE 板号='板甲'").fetchone()
        assert st["休眠态"] == "休眠中"
        assert st["水位摘要"] == 摘要
        assert c.execute("SELECT COUNT(*) FROM 唤醒票簿").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM 唤醒证据簿").fetchone()[0] == 0
        b = c.execute("SELECT * FROM 总线台 WHERE 总线键='板甲:SPI0'").fetchone()
        assert b["占用态"] == "占用" and b["持有租约"] == 租约号
    finally:
        c.close()

    # 无注入重试：同票正例收口
    w = client.post("/唤醒湾/唤醒", json={"板号": "板甲"})
    assert w.status_code == 200, w.text
    wd = w.json()
    assert wd["核对位"] is True
    assert wd["持有证数"] == 1
    assert wd["证据"][0]["租约号"] == 租约号
    v = client.get("/唤醒湾/核证", params={"板号": "板甲"}).json()
    assert v["核对位"] is True


def test_休眠窗内关释_唤醒落作废证_有据拼回空闲(client):
    _读夹具("缺口-显式作废证拼回空闲.json")
    assert client.post("/演示/复位").status_code == 200
    r = client.post("/会话廊/开", json={"外设号": "外设闪存"})
    assert r.status_code == 200
    会话号 = r.json()["会话号"]
    租约号 = r.json()["租约号"]

    assert client.post("/唤醒湾/休眠", json={"板号": "板甲"}).status_code == 200

    # 休眠窗内正常关释（不是新开会话，允许）：同票释租，总线拼回空闲
    cl = client.post("/会话廊/关", json={"会话号": 会话号})
    assert cl.status_code == 200, cl.text
    buses = {b["总线键"]: b for b in client.get("/总线台").json()}
    assert buses["板甲:SPI0"]["占用态"] == "空闲"
    assert buses["板甲:SPI0"]["持有租约"] == ""

    # 唤醒：核到显式作废事实 → 同票作废证
    w = client.post("/唤醒湾/唤醒", json={"板号": "板甲"})
    assert w.status_code == 200, w.text
    wd = w.json()
    assert wd["核对位"] is True
    assert wd["持有证数"] == 0
    assert wd["作废证数"] == 1
    证 = wd["证据"][0]
    assert 证["证据态"] == "作废证"
    assert 证["落点占用态"] == "空闲"
    assert 证["租约号"] == 租约号

    buses = {b["总线键"]: b for b in client.get("/总线台").json()}
    assert buses["板甲:SPI0"]["占用态"] == "空闲"
    assert buses["板甲:SPI0"]["持有租约"] == ""
    assert buses["板甲:SPI0"]["休眠灯"] == "灭"

    cut = client.get(
        "/唤醒湾/揭证再读", params={"板号": "板甲", "总线键": "板甲:SPI0"}
    ).json()
    row = cut["切开"][0]
    assert row["占用仍在"] is False
    assert row["恢复证据可查"] is True
    assert row["恢复证据态"] == "作废证"
    assert row["同向"] is True
    assert "作废证" in row["结论"]

    v = client.get("/唤醒湾/核证", params={"板号": "板甲"}).json()
    assert v["核对位"] is True
    bd = v["板卡"][0]
    assert bd["作废证数"] == 1
    assert bd["恢复证据有无"] is True
    assert bd["漂错"] == []

    c = 连接()
    try:
        t = c.execute("SELECT 态 FROM 租约簿 WHERE 租约号=?", (租约号,)).fetchone()
        assert t["态"] == "已释"
        # 主链核证同样通过（空闲总线 + 已释租约 + 关会话）
        assert 总线外设闩.核证(c)["核对位"] is True
    finally:
        c.close()


def test_唤醒恢复与超时扫描作废无关(client):
    """把租约开时回拨到远古，唤醒仍只按水位/证据对拍恢复。

    租约超时作废模块仍是空桩（状态=空桩），唤醒链不导入、不调用它。
    """
    assert client.post("/演示/复位").status_code == 200
    r = client.post("/会话廊/开", json={"外设号": "外设闪存"})
    租约号 = r.json()["租约号"]
    c = 连接()
    try:
        c.execute(
            "UPDATE 租约簿 SET 开时='2000-01-01T00:00:00Z' WHERE 租约号=?",
            (租约号,),
        )
        c.commit()
        桩 = c.execute("SELECT 状态 FROM 空桩 WHERE 名='租约超时作废'").fetchone()
        assert 桩["状态"] == "空桩"  # 超时扫描未被唤醒故事线替代/启用
        醒桩 = c.execute("SELECT 状态 FROM 空桩 WHERE 名='休眠唤醒占线'").fetchone()
        assert "同票唤醒臂" in 醒桩["状态"]
    finally:
        c.close()

    assert client.post("/唤醒湾/休眠", json={"板号": "板甲"}).status_code == 200
    w = client.post("/唤醒湾/唤醒", json={"板号": "板甲"})
    assert w.status_code == 200, w.text
    assert w.json()["核对位"] is True
    assert w.json()["持有证数"] == 1
    v = client.get("/唤醒湾/核证", params={"板号": "板甲"}).json()
    assert v["核对位"] is True
    assert v["唤醒漂错数"] == 0
