"""休眠唤醒占线 · 第十七题（buslatch 17-wake-hold-line）。

定死正确性
----------
板卡休眠再唤醒后，唤醒前的有效占线必须可核回：

* **持有证据**（恢复证，证据态=持有证）——同票重钉占用列与租约世代；或
* **显式作废证据**（证据态=作废证）——同票把占用拼回空闲。

无证漂空闲、假占用、世代对不上休眠前水位，一律判错，落错码
``唤醒占线漂`` 并整票回滚。

全局只贯彻一条架构路：**同票唤醒臂**。

* 休眠只钉「休眠水位」（每总线的占用态 / 持有租约 / 世代指纹），休眠灯与
  占用列分列，不改占用列；
* 唤醒在**一笔事务**内完成：开唤醒票 → 逐线「揭证（核租约簿）→ 再读
  占用列」→ 同笔写恢复证 / 作废证并钉占用 → 板卡翻清醒 → 票落已落。
  任一线无证或世代不符，整票回滚（半截唤醒回到休眠前水位），漂移另开
  审计连接落 ``冲突账``（错码=唤醒占线漂），调用方收到失败闭；
* 休眠窗内、以及休眠/唤醒与开会话交错时，开会话在同一板锁 +
  ``BEGIN IMMEDIATE`` 下被拒（错码=休眠窗禁开 / 唤醒开交错）；
* 唤醒恢复故事线与「租约超时作废」扫描完全无关：这里只核对休眠水位与
  租约簿现存证据，不跑任何超时扫描。

缺口唤醒臂（允许触达读口、钉缺口、熄灭宣称、无证拼回空闲）只作为
``fixtures/唤醒缺口夹`` 的负例/备路数据与分册断言存在，运行时不启用。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from pathlib import Path

from app.db import 预置目录, 连接
from app.modules.总线外设闩 import 现在, 新号

# ---------------------------------------------------------------------------
# 常量与错码（错码「唤醒占线漂」须与唤醒核证核对位同屏可见）
# ---------------------------------------------------------------------------

臂名 = "同票"
唤醒臂 = "同票唤醒臂"

错码_唤醒漂 = "唤醒占线漂"
错码_休眠禁开 = "休眠窗禁开"
错码_交错 = "唤醒开交错"
错码_非休眠窗 = "非休眠窗"
错码_半截 = "半截唤醒回滚"

灯亮 = "亮"
灯灭 = "灭"

态_休眠中 = "休眠中"
态_清醒 = "清醒"

证_持有 = "持有证"
证_作废 = "作废证"

票_进行 = "进行"
票_已落 = "已落"
票_回滚 = "回滚"


class 唤醒异常(Exception):
    """唤醒湾失败闭异常；``错码`` 会原样进入 HTTP 409 响应体。"""

    def __init__(self, 消息: str, 错码: str = "", 明细=None):
        super().__init__(消息)
        self.错码 = 错码
        self.明细 = 明细 or []


class 唤醒漂移异常(唤醒异常):
    """揭证后再读发现无证漂闲 / 假占用 / 世代不符：整拒并落漂错账。"""

    def __init__(self, 板号: str, 漂项: list[dict], 票号: str):
        self.漂项 = 漂项
        self.票号 = 票号
        摘要 = "；".join(f"{x['总线键']}:{x['原因']}" for x in 漂项)
        super().__init__(
            f"唤醒占线漂（{板号}）：{摘要}",
            错码=错码_唤醒漂,
            明细=漂项,
        )


class 唤醒撕裂(唤醒异常):
    """故障注入：模拟半截唤醒（恢复证已落、占用未提交）。"""

    def __init__(self, 位置: str):
        super().__init__(f"半截唤醒注入于 {位置}，整票回滚", 错码=错码_半截)


# ---------------------------------------------------------------------------
# 板级串行锁：休眠 / 唤醒 / 开会话（同板）进程内互斥；SQLite 写事务再兜底
# ---------------------------------------------------------------------------

_板锁表: dict[str, threading.RLock] = {}
_板锁闸 = threading.Lock()


def 板锁(板号: str) -> threading.RLock:
    with _板锁闸:
        if 板号 not in _板锁表:
            _板锁表[板号] = threading.RLock()
        return _板锁表[板号]


def 取板锁(板号: str) -> threading.RLock:
    return 板锁(板号)


# ---------------------------------------------------------------------------
# 建表与复位
# ---------------------------------------------------------------------------

def 初始化(c) -> None:
    c.executescript(
        """
CREATE TABLE IF NOT EXISTS 板卡休眠册 (
  板号 TEXT PRIMARY KEY,
  休眠态 TEXT NOT NULL DEFAULT '清醒',
  水位JSON TEXT NOT NULL DEFAULT '[]',
  水位摘要 TEXT NOT NULL DEFAULT '',
  休眠时 TEXT NOT NULL DEFAULT '',
  唤醒时 TEXT NOT NULL DEFAULT '',
  唤醒票号 TEXT NOT NULL DEFAULT '',
  休眠轮次 INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS 唤醒票簿 (
  票号 TEXT PRIMARY KEY,
  板号 TEXT NOT NULL,
  臂 TEXT NOT NULL DEFAULT '同票',
  态 TEXT NOT NULL DEFAULT '进行',
  水位摘要 TEXT NOT NULL DEFAULT '',
  证据数 INTEGER NOT NULL DEFAULT 0,
  漂错数 INTEGER NOT NULL DEFAULT 0,
  开时 TEXT NOT NULL,
  收时 TEXT NOT NULL DEFAULT '',
  备注 TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS 唤醒证据簿 (
  证据号 TEXT PRIMARY KEY,
  票号 TEXT NOT NULL,
  板号 TEXT NOT NULL,
  总线键 TEXT NOT NULL,
  租约号 TEXT NOT NULL DEFAULT '',
  世代 INTEGER NOT NULL DEFAULT 1,
  世代摘要 TEXT NOT NULL DEFAULT '',
  证据态 TEXT NOT NULL,
  落点占用态 TEXT NOT NULL,
  可查 INTEGER NOT NULL DEFAULT 1,
  记时 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_唤醒证据_板 ON 唤醒证据簿(板号, 总线键);
CREATE INDEX IF NOT EXISTS idx_唤醒票_板 ON 唤醒票簿(板号);
"""
    )


def 复位唤醒账(c) -> None:
    """演示复位 / 测试复位时把唤醒湾账册清空（板卡册与总线台由主链复位）。"""
    初始化(c)
    c.execute("DELETE FROM 唤醒证据簿")
    c.execute("DELETE FROM 唤醒票簿")
    c.execute("DELETE FROM 板卡休眠册")
    c.execute("DELETE FROM 冲突账 WHERE 错码=?", (错码_唤醒漂,))


def 标记已落桩(c) -> None:
    try:
        c.execute(
            "UPDATE 空桩 SET 状态=? WHERE 名=?",
            (f"{唤醒臂}·已落", "休眠唤醒占线"),
        )
    except sqlite3.Error:
        # 空桩表尚未建（直接调用模块的场景）不影响唤醒主链
        pass


# ---------------------------------------------------------------------------
# 水位与世代摘要
# ---------------------------------------------------------------------------

def 世代指纹(租约号: str, 世代) -> str:
    return hashlib.sha256(f"{租约号}|{世代}".encode("utf-8")).hexdigest()[:12]


def 水位摘要(水位: list[dict]) -> str:
    骨架 = sorted(
        [
            [w.get("总线键", ""), w.get("持有租约", ""), int(w.get("世代") or 0)]
            for w in 水位
        ],
        key=lambda x: x[0],
    )
    return hashlib.sha256(
        json.dumps(骨架, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]


def _拍水位(c, 板号: str) -> list[dict]:
    """休眠前水位：按总线台逐线拍占用列 + 租约簿世代（对拍基准）。"""
    水位: list[dict] = []
    buses = c.execute(
        "SELECT * FROM 总线台 WHERE 板号=? ORDER BY 总线键", (板号,)
    ).fetchall()
    for b in buses:
        租约号 = b["持有租约"] or ""
        世代 = 0
        租约态 = ""
        持有会话 = ""
        指纹 = ""
        if 租约号:
            t = c.execute(
                "SELECT * FROM 租约簿 WHERE 租约号=?", (租约号,)
            ).fetchone()
            if t:
                世代 = int(t["世代"] or 1)
                租约态 = t["态"]
                持有会话 = t["持有会话"] or ""
                指纹 = 世代指纹(租约号, 世代)
        水位.append(
            {
                "总线键": b["总线键"],
                "占用态": b["占用态"],
                "持有租约": 租约号,
                "世代": 世代,
                "租约态": 租约态,
                "持有会话": 持有会话,
                "指纹": 指纹,
            }
        )
    return 水位


# ---------------------------------------------------------------------------
# 休眠：钉水位、亮休眠灯；不动占用列（灯与占用分列）
# ---------------------------------------------------------------------------

def 休眠(c, 板号: str) -> dict:
    锁 = 板锁(板号)
    锁.acquire()
    try:
        c.execute("BEGIN IMMEDIATE")
        try:
            板 = c.execute("SELECT * FROM 板卡册 WHERE 板号=?", (板号,)).fetchone()
            if not 板:
                c.rollback()
                raise 唤醒异常(f"板卡未入册：{板号}", 错码="板卡不存在")
            旧 = c.execute(
                "SELECT * FROM 板卡休眠册 WHERE 板号=?", (板号,)
            ).fetchone()
            if 旧 and 旧["休眠态"] == 态_休眠中:
                c.commit()  # 幂等：已在休眠窗，原样回水位
                return {
                    "板号": 板号,
                    "休眠态": 态_休眠中,
                    "休眠灯": 灯亮,
                    "幂等": True,
                    "水位摘要": 旧["水位摘要"],
                    "休眠时": 旧["休眠时"],
                    "占线数": sum(
                        1
                        for w in json.loads(旧["水位JSON"] or "[]")
                        if w["占用态"] == "占用"
                    ),
                }
            水位 = _拍水位(c, 板号)
            摘要 = 水位摘要(水位)
            ts = 现在()
            轮次 = int(旧["休眠轮次"] or 0) + 1 if 旧 else 1
            c.execute(
                """
INSERT INTO 板卡休眠册(板号,休眠态,水位JSON,水位摘要,休眠时,唤醒时,唤醒票号,休眠轮次)
VALUES(?,?,?,?,?,?,?,?)
ON CONFLICT(板号) DO UPDATE SET
  休眠态=excluded.休眠态, 水位JSON=excluded.水位JSON, 水位摘要=excluded.水位摘要,
  休眠时=excluded.休眠时, 唤醒时='', 唤醒票号='', 休眠轮次=excluded.休眠轮次
""",
                (板号, 态_休眠中, json.dumps(水位, ensure_ascii=False), 摘要, ts, "", "", 轮次),
            )
            c.commit()
        except 唤醒异常:
            raise
        except sqlite3.OperationalError as e:
            c.rollback()
            raise 唤醒异常(f"休眠与其他操作交错，失败闭：{e}", 错码=错码_交错) from e
        except Exception:
            c.rollback()
            raise
        占线数 = sum(1 for w in 水位 if w["占用态"] == "占用")
        return {
            "板号": 板号,
            "休眠态": 态_休眠中,
            "休眠灯": 灯亮,
            "幂等": False,
            "水位摘要": 摘要,
            "休眠时": ts,
            "休眠轮次": 轮次,
            "占线数": 占线数,
            "水位": 水位,
        }
    finally:
        锁.release()


# ---------------------------------------------------------------------------
# 开会话侧的休眠窗闸（由主链 总线外设闩.开会话 在同一板锁/事务内调用）
# ---------------------------------------------------------------------------

def 窗内校验(c, 板号: str) -> None:
    """开会话前调用：板卡处于休眠窗即失败闭。"""
    st = c.execute(
        "SELECT 休眠态 FROM 板卡休眠册 WHERE 板号=?", (板号,)
    ).fetchone()
    if st and st["休眠态"] == 态_休眠中:
        raise 唤醒异常(
            f"休眠窗内禁止新开会话（板卡 {板号} 休眠中）",
            错码=错码_休眠禁开,
        )


# ---------------------------------------------------------------------------
# 漂错审计：独立连接落冲突账（唤醒票回滚不带走失败证据）
# ---------------------------------------------------------------------------

def _记漂错(板号: str, 漂项: list[dict], 票号: str) -> None:
    c2 = 连接()
    try:
        for it in 漂项:
            c2.execute(
                """
INSERT INTO 冲突账(冲突号,总线键,败方会话,胜出租约,错码,记时)
VALUES(?,?,?,?,?,?)
""",
                (
                    新号("冲突"),
                    it.get("总线键", ""),
                    it.get("持有会话", ""),
                    it.get("租约号", ""),
                    错码_唤醒漂,
                    现在(),
                ),
            )
        c2.commit()
    finally:
        c2.close()


# ---------------------------------------------------------------------------
# 唤醒：同票唤醒臂主核
# ---------------------------------------------------------------------------

def 唤醒(c, 板号: str, *, 撕裂点: str = "") -> dict:
    """唤醒一块休眠板卡。

    成功：唤醒票、恢复证据、占用列重钉、板卡翻清醒在同一事务提交。
    失败（无证 / 世代不符 / 半截注入）：整票回滚，板卡仍在休眠前水位；
    漂移落 ``冲突账`` 错码 ``唤醒占线漂`` 并抛 :class:`唤醒漂移异常`。
    """
    锁 = 板锁(板号)
    锁.acquire()
    try:
        c.execute("BEGIN IMMEDIATE")
        票号 = ""
        try:
            板 = c.execute("SELECT * FROM 板卡册 WHERE 板号=?", (板号,)).fetchone()
            if not 板:
                c.rollback()
                raise 唤醒异常(f"板卡未入册：{板号}", 错码="板卡不存在")
            st = c.execute(
                "SELECT * FROM 板卡休眠册 WHERE 板号=?", (板号,)
            ).fetchone()
            if not st or st["休眠态"] != 态_休眠中:
                c.rollback()
                raise 唤醒异常(
                    f"板卡 {板号} 不在休眠窗，没有可核回的唤醒水位",
                    错码=错码_非休眠窗,
                )
            水位 = json.loads(st["水位JSON"] or "[]")
            票号 = 新号("唤醒票")
            ts = 现在()
            c.execute(
                """
INSERT INTO 唤醒票簿(票号,板号,臂,态,水位摘要,证据数,漂错数,开时,收时,备注)
VALUES(?,?,?,?,?,?,?,?,?,?)
""",
                (票号, 板号, 臂名, 票_进行, st["水位摘要"], 0, 0, ts, "", ""),
            )

            证据: list[dict] = []
            漂项: list[dict] = []

            for w in 水位:
                键 = w["总线键"]
                水租约 = w.get("持有租约", "")
                水世代 = int(w.get("世代") or 0)

                # —— 先读占用列（唤醒面的占用半边）——
                bus = c.execute(
                    "SELECT * FROM 总线台 WHERE 总线键=?", (键,)
                ).fetchone()
                if not bus:
                    漂项.append(
                        {
                            "总线键": 键,
                            "租约号": 水租约,
                            "持有会话": w.get("持有会话", ""),
                            "原因": "休眠水位对应的总线行缺失",
                        }
                    )
                    continue

                # —— 揭证：以租约簿为持有/作废证据源头 ——
                lease = (
                    c.execute(
                        "SELECT * FROM 租约簿 WHERE 租约号=?", (水租约,)
                    ).fetchone()
                    if 水租约
                    else None
                )
                现占用 = bus["占用态"]
                现租约号 = bus["持有租约"] or ""

                if w["占用态"] != "占用":
                    # 水位即空闲：占用列必须同为空闲，否则是假占用
                    if 现占用 == "占用" and 现租约号:
                        漂项.append(
                            {
                                "总线键": 键,
                                "租约号": 现租约号,
                                "持有会话": "",
                                "原因": "休眠水位为空闲，唤醒再读却见占用（假占用）",
                            }
                        )
                    continue

                # 水位为占用。形态一：占用列已在休眠窗内被关释拼回空闲 ——
                # 必须核到显式作废事实，否则就是无证漂空闲。
                if 现占用 == "空闲" and not 现租约号:
                    if lease is not None and lease["态"] in ("已释", "已作废"):
                        证号 = 新号("唤醒证")
                        摘要 = 世代指纹(水租约, 水世代)
                        c.execute(
                            """
INSERT INTO 唤醒证据簿(证据号,票号,板号,总线键,租约号,世代,世代摘要,证据态,落点占用态,可查,记时)
VALUES(?,?,?,?,?,?,?,?,?,?,?)
""",
                            (
                                证号, 票号, 板号, 键, 水租约, 水世代, 摘要,
                                证_作废, "空闲", 1, ts,
                            ),
                        )
                        证据.append(
                            {
                                "证据号": 证号,
                                "总线键": 键,
                                "租约号": 水租约,
                                "世代": 水世代,
                                "世代摘要": 摘要,
                                "证据态": 证_作废,
                                "落点占用态": "空闲",
                            }
                        )
                    else:
                        漂项.append(
                            {
                                "总线键": 键,
                                "租约号": 水租约,
                                "持有会话": w.get("持有会话", ""),
                                "原因": "唤醒前占线已漂空闲，但核不到显式作废证据（无证漂空闲）",
                            }
                        )
                    continue

                # 形态二：占用列仍在，但钉的不是水位租约 —— 漂移/串线
                if 现占用 != "占用" or 现租约号 != 水租约:
                    漂项.append(
                        {
                            "总线键": 键,
                            "租约号": 水租约,
                            "持有会话": w.get("持有会话", ""),
                            "原因": (
                                f"占用列与休眠水位不一致：水位={水租约 or '空'} "
                                f"现读={现占用}/{现租约号 or '空'}"
                            ),
                        }
                    )
                    continue

                # 形态三：占用列仍钉着水位租约 —— 揭证核持有或显式作废
                if lease is None:
                    漂项.append(
                        {
                            "总线键": 键,
                            "租约号": 水租约,
                            "持有会话": w.get("持有会话", ""),
                            "原因": "唤醒前有效占线核不到租约持有证据（无证）",
                        }
                    )
                    continue

                现世代 = int(lease["世代"] or 1)
                if lease["态"] == "有效" and lease["总线键"] == 键 and 现世代 == 水世代:
                    # 持有证据成立：同票落持有证 + 同笔重钉占用
                    证号 = 新号("唤醒证")
                    摘要 = 世代指纹(水租约, 现世代)
                    c.execute(
                        """
INSERT INTO 唤醒证据簿(证据号,票号,板号,总线键,租约号,世代,世代摘要,证据态,落点占用态,可查,记时)
VALUES(?,?,?,?,?,?,?,?,?,?,?)
""",
                        (
                            证号, 票号, 板号, 键, 水租约, 现世代, 摘要,
                            证_持有, "占用", 1, ts,
                        ),
                    )
                    c.execute(
                        "UPDATE 总线台 SET 占用态='占用', 持有租约=?, 更新时=? WHERE 总线键=?",
                        (水租约, ts, 键),
                    )
                    # —— 揭证后再读占用：必须与证据同向，否则整拒 ——
                    复读 = c.execute(
                        "SELECT 占用态,持有租约 FROM 总线台 WHERE 总线键=?", (键,)
                    ).fetchone()
                    if (
                        not 复读
                        or 复读["占用态"] != "占用"
                        or 复读["持有租约"] != 水租约
                    ):
                        漂项.append(
                            {
                                "总线键": 键,
                                "租约号": 水租约,
                                "持有会话": w.get("持有会话", ""),
                                "原因": "揭证后再读占用与持有证不同向，整拒",
                            }
                        )
                        continue
                    证据.append(
                        {
                            "证据号": 证号,
                            "总线键": 键,
                            "租约号": 水租约,
                            "世代": 现世代,
                            "世代摘要": 摘要,
                            "证据态": 证_持有,
                            "落点占用态": "占用",
                        }
                    )
                    if 撕裂点 == "证据后":
                        raise 唤醒撕裂("恢复证已落、占用未提交")
                elif lease["态"] in ("已释", "已作废"):
                    # 显式作废证据：同票落作废证，占用有据拼回空闲
                    证号 = 新号("唤醒证")
                    摘要 = 世代指纹(水租约, 水世代)
                    c.execute(
                        """
INSERT INTO 唤醒证据簿(证据号,票号,板号,总线键,租约号,世代,世代摘要,证据态,落点占用态,可查,记时)
VALUES(?,?,?,?,?,?,?,?,?,?,?)
""",
                        (
                            证号, 票号, 板号, 键, 水租约, 水世代, 摘要,
                            证_作废, "空闲", 1, ts,
                        ),
                    )
                    c.execute(
                        "UPDATE 总线台 SET 占用态='空闲', 持有租约='', 更新时=? WHERE 总线键=?",
                        (ts, 键),
                    )
                    复读 = c.execute(
                        "SELECT 占用态,持有租约 FROM 总线台 WHERE 总线键=?", (键,)
                    ).fetchone()
                    if not 复读 or 复读["占用态"] != "空闲" or 复读["持有租约"]:
                        漂项.append(
                            {
                                "总线键": 键,
                                "租约号": 水租约,
                                "持有会话": w.get("持有会话", ""),
                                "原因": "作废证落账后再读空闲列失败，整拒",
                            }
                        )
                        continue
                    证据.append(
                        {
                            "证据号": 证号,
                            "总线键": 键,
                            "租约号": 水租约,
                            "世代": 水世代,
                            "世代摘要": 摘要,
                            "证据态": 证_作废,
                            "落点占用态": "空闲",
                        }
                    )
                else:
                    漂项.append(
                        {
                            "总线键": 键,
                            "租约号": 水租约,
                            "持有会话": w.get("持有会话", ""),
                            "原因": (
                                f"租约态/世代对拍失败：水位世代={水世代} "
                                f"现行世代={现世代} 租约态={lease['态']}"
                            ),
                        }
                    )
                    continue

                if 撕裂点 == "提交前":
                    raise 唤醒撕裂("提交前注入")

            if 漂项:
                # 同票整拒：票 / 证据 / 占用改写全部随事务回滚
                c.rollback()
                _记漂错(板号, 漂项, 票号)
                raise 唤醒漂移异常(板号, 漂项, 票号)

            # 全部线同向收口：板卡翻清醒（休眠灯灭），票落已落
            c.execute(
                "UPDATE 板卡休眠册 SET 休眠态=?, 唤醒时=?, 唤醒票号=? WHERE 板号=?",
                (态_清醒, ts, 票号, 板号),
            )
            c.execute(
                "UPDATE 唤醒票簿 SET 态=?, 证据数=?, 收时=? WHERE 票号=?",
                (票_已落, len(证据), ts, 票号),
            )
            c.commit()
        except 唤醒漂移异常:
            raise
        except 唤醒异常:
            c.rollback()
            raise
        except sqlite3.OperationalError as e:
            c.rollback()
            raise 唤醒异常(f"唤醒与其他操作交错，失败闭：{e}", 错码=错码_交错) from e
        except Exception:
            c.rollback()
            raise

        for _e in 证据:
            _e["票号"] = 票号
        return {
            "板号": 板号,
            "臂": 唤醒臂,
            "票号": 票号,
            "休眠态": 态_清醒,
            "休眠灯": 灯灭,
            "唤醒时": ts,
            "水位摘要": st["水位摘要"],
            "证据数": len(证据),
            "持有证数": sum(1 for e in 证据 if e["证据态"] == 证_持有),
            "作废证数": sum(1 for e in 证据 if e["证据态"] == 证_作废),
            "证据": 证据,
            "核对位": True,
            "错码": "",
        }
    finally:
        锁.release()


# ---------------------------------------------------------------------------
# 唤醒面切开读：揭证（恢复证有无）与再读（占用是否仍在）分半边交回
# ---------------------------------------------------------------------------

def _板切查(c, 板号: str) -> list[dict]:
    st = c.execute(
        "SELECT * FROM 板卡休眠册 WHERE 板号=?", (板号,)
    ).fetchone()
    休眠中 = bool(st and st["休眠态"] == 态_休眠中)
    水位 = json.loads(st["水位JSON"] or "[]") if st else []
    水位映射 = {w["总线键"]: w for w in 水位}
    buses = c.execute(
        "SELECT * FROM 总线台 WHERE 板号=? ORDER BY 总线键", (板号,)
    ).fetchall()
    切列: list[dict] = []
    for b in buses:
        键 = b["总线键"]
        w = 水位映射.get(键)
        ev = c.execute(
            """
SELECT * FROM 唤醒证据簿
WHERE 板号=? AND 总线键=? ORDER BY 记时 DESC, 证据号 DESC LIMIT 1
""",
            (板号, 键),
        ).fetchone()
        lease = None
        if b["持有租约"]:
            lease = c.execute(
                "SELECT * FROM 租约簿 WHERE 租约号=?", (b["持有租约"],)
            ).fetchone()

        水位世代 = int(w["世代"]) if w and w.get("世代") else None
        现行世代 = None
        if lease:
            现行世代 = int(lease["世代"] or 1)
        elif ev:
            现行世代 = int(ev["世代"] or 1)
        世代对拍 = True if 水位世代 is None else (现行世代 == 水位世代)

        row = {
            "板号": 板号,
            "总线键": 键,
            "休眠态": st["休眠态"] if st else 态_清醒,
            "休眠灯": 灯亮 if 休眠中 else 灯灭,
            # —— 占用半边（再读口）——
            "占用态": b["占用态"],
            "持有租约": b["持有租约"] or "",
            "占用仍在": b["占用态"] == "占用",
            # —— 证据半边（揭证口）——
            "恢复证据号": ev["证据号"] if ev else "",
            "恢复证据态": ev["证据态"] if ev else "",
            "恢复证据可查": bool(ev and ev["可查"] == 1),
            "恢复证据有无": bool(ev),
            # —— 世代对拍 ——
            "水位世代": 水位世代,
            "现行世代": 现行世代,
            "世代对拍": 世代对拍,
            "世代摘要": ev["世代摘要"] if ev else (w.get("指纹", "") if w else ""),
            # —— 同向裁决 ——
            "同向": False,
            "唤醒范围": True,
            "结论": "",
        }

        if 休眠中:
            if w and w["占用态"] == "占用":
                if b["占用态"] == "占用" and (b["持有租约"] or "") == w.get("持有租约", ""):
                    if lease is None:
                        row["结论"] = "无证：占用列悬挂租约已不可核（唤醒将整拒，错码唤醒占线漂）"
                    elif lease["态"] == "有效" and 世代对拍:
                        row["同向"] = True
                        row["结论"] = "水位占线与租约世代对拍一致，待同票唤醒揭证"
                    elif lease["态"] in ("已释", "已作废"):
                        row["同向"] = True
                        row["待作废"] = True
                        row["结论"] = "租约已显式作废，唤醒将落作废证并拼回空闲"
                    else:
                        row["结论"] = (
                            f"世代/租约态不符：水位世代={水位世代} 现行={现行世代}"
                        )
                elif b["占用态"] == "空闲":
                    row["同向"] = True
                    row["待作废"] = True
                    row["结论"] = "休眠窗内已关释，待唤醒落显式作废证"
                else:
                    row["结论"] = "占用列与休眠水位不一致（漂移）"
            else:
                if b["占用态"] == "空闲":
                    row["同向"] = True
                    row["结论"] = "水位空闲，占用列同为空闲"
                else:
                    row["结论"] = "休眠水位为空闲却现占用（假占用）"
        else:
            水位曾占 = bool(w and w["占用态"] == "占用")
            if b["占用态"] == "占用":
                if (
                    ev
                    and ev["证据态"] == 证_持有
                    and ev["可查"] == 1
                    and (b["持有租约"] or "") == ev["租约号"]
                    and 世代对拍
                ):
                    row["同向"] = True
                    row["唤醒范围"] = True
                    row["结论"] = "占用列与持有恢复证同向，世代对拍一致"
                elif not 水位曾占 and lease and lease["态"] == "有效":
                    # 休眠水位中本为空闲：这是唤醒完成后新开会话的占线，
                    # 归主链租约核证，不属于唤醒恢复故事线。
                    row["同向"] = True
                    row["唤醒范围"] = False
                    row["结论"] = "唤醒后新占线（休眠水位为空闲），由主链租约/会话核证"
                else:
                    row["结论"] = "占用无持有恢复证或世代不符（无证假占用）"
            else:
                if ev and ev["证据态"] == 证_作废:
                    row["同向"] = True
                    row["唤醒范围"] = True
                    row["结论"] = "空闲由显式作废证同票收口"
                elif w and w["占用态"] == "空闲":
                    row["同向"] = True
                    row["唤醒范围"] = False
                    row["结论"] = "空闲与休眠水位一致（本无占线）"
                elif 水位曾占:
                    row["结论"] = "唤醒前占线无证漂空闲（红，错码唤醒占线漂）"
                else:
                    row["同向"] = True
                    row["唤醒范围"] = False
                    row["结论"] = "全程空闲"
        切列.append(row)
    return 切列


def 揭证再读视图(c, 板号: str = "", 总线键: str = "") -> dict:
    """唤醒面切开读：占用是否仍在、恢复证是否可查，分半边交回。"""
    板列表 = [板号] if 板号 else [
        r["板号"] for r in c.execute("SELECT 板号 FROM 板卡册 ORDER BY 板号").fetchall()
    ]
    切开 = []
    for 号 in 板列表:
        for row in _板切查(c, 号):
            if 总线键 and row["总线键"] != 总线键:
                continue
            切开.append(row)
    return {
        "唤醒臂": 唤醒臂,
        "切开": 切开,
        "全部同向": all(r["同向"] for r in 切开) if 切开 else True,
    }


# ---------------------------------------------------------------------------
# 唤醒核证：按板号交回 占用态 / 恢复证据有无 / 世代摘要 / 核对位
# ---------------------------------------------------------------------------

def 唤醒核证(c, 板号: str = "") -> dict:
    板列表 = [板号] if 板号 else [
        r["板号"] for r in c.execute("SELECT 板号 FROM 板卡册 ORDER BY 板号").fetchall()
    ]
    板卡 = []
    问题: list[str] = []
    漂错总数 = 0
    for 号 in 板列表:
        切列 = _板切查(c, 号)
        st = c.execute(
            "SELECT * FROM 板卡休眠册 WHERE 板号=?", (号,)
        ).fetchone()
        证据行 = [
            dict(r)
            for r in c.execute(
                "SELECT * FROM 唤醒证据簿 WHERE 板号=? ORDER BY 记时, 证据号", (号,)
            ).fetchall()
        ]
        票行 = [
            dict(r)
            for r in c.execute(
                "SELECT * FROM 唤醒票簿 WHERE 板号=? ORDER BY 开时 DESC, 票号 DESC", (号,)
            ).fetchall()
        ]
        漂错 = [
            dict(r)
            for r in c.execute(
                "SELECT * FROM 冲突账 WHERE 错码=? AND 总线键 LIKE ? ORDER BY 记时 DESC",
                (错码_唤醒漂, f"{号}:%"),
            ).fetchall()
        ]
        漂错总数 += len(漂错)
        板核对 = all(r["同向"] for r in 切列)
        for r in 切列:
            if not r["同向"]:
                问题.append(f"[{号}/{r['总线键']}] {r['结论']}")
        世代明细 = {
            r["总线键"]: {
                "水位世代": r["水位世代"],
                "现行世代": r["现行世代"],
                "对拍": r["世代对拍"],
                "世代摘要": r["世代摘要"],
            }
            for r in 切列
        }
        板卡.append(
            {
                "板号": 号,
                "休眠态": st["休眠态"] if st else 态_清醒,
                "休眠灯": 灯亮 if (st and st["休眠态"] == 态_休眠中) else 灯灭,
                "占用态": {r["总线键"]: r["占用态"] for r in 切列},
                "占用列": 切列,
                "恢复证据有无": len(证据行) > 0,
                "恢复证据数": len(证据行),
                "持有证数": sum(1 for e in 证据行 if e["证据态"] == 证_持有),
                "作废证数": sum(1 for e in 证据行 if e["证据态"] == 证_作废),
                "恢复证据": 证据行,
                "世代摘要": {
                    "水位摘要": st["水位摘要"] if st else "",
                    "明细": 世代明细,
                    "全部对拍": all(r["世代对拍"] for r in 切列),
                },
                "最近票": 票行[0] if 票行 else None,
                "漂错": 漂错,
                "核对位": 板核对,
            }
        )
    return {
        "唤醒臂": 唤醒臂,
        "核对位": len(问题) == 0,
        "问题": 问题,
        "板卡": 板卡,
        "唤醒漂错数": 漂错总数,
        "错码_唤醒漂": 错码_唤醒漂,
    }


def 休眠板卡数(c) -> int:
    return c.execute(
        "SELECT COUNT(*) FROM 板卡休眠册 WHERE 休眠态=?", (态_休眠中,)
    ).fetchone()[0]


def 唤醒漂错数(c) -> int:
    try:
        return c.execute(
            "SELECT COUNT(*) FROM 冲突账 WHERE 错码=?", (错码_唤醒漂,)
        ).fetchone()[0]
    except sqlite3.Error:
        return 0


# ---------------------------------------------------------------------------
# 夹具分册：fixtures/唤醒同票夹 与 fixtures/唤醒缺口夹
# ---------------------------------------------------------------------------

def 夹具根目录() -> Path:
    return Path(预置目录)


def 列出夹具() -> dict:
    根 = 夹具根目录()

    def _列(夹名: str) -> list[str]:
        d = 根 / 夹名
        if not d.exists():
            return []
        return sorted(p.name for p in d.glob("*.json"))

    return {
        "同票夹": "唤醒同票夹",
        "缺口夹": "唤醒缺口夹",
        "同票文件": _列("唤醒同票夹"),
        "缺口文件": _列("唤醒缺口夹"),
        "目录": str(根),
    }


def 读夹具(夹名: str, 文件名: str) -> dict:
    p = 夹具根目录() / 夹名 / 文件名
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)
