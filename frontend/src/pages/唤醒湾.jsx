import React, { useCallback, useEffect, useState } from "react";
import { 取, 递 } from "../api.js";
import "./唤醒湾.css";

const 板列表 = ["板甲", "板乙"];

function 解析错(e) {
  const raw = String(e?.message || e || "操作失败");
  try {
    const j = JSON.parse(raw);
    return { 消息: j.detail || raw, 错码: j.错码 || "" };
  } catch {
    return { 消息: raw, 错码: "" };
  }
}

function 芯片({ 文, 类 }) {
  return <span className={`湾芯 ${类 || ""}`}>{文}</span>;
}

export default function 唤醒湾() {
  const [板号, set板号] = useState("板甲");
  const [核, set核] = useState(null);
  const [夹具, set夹具] = useState(null);
  const [err, setErr] = useState(null);
  const [忙, set忙] = useState("");
  const [msg, setMsg] = useState("");

  const 重载 = useCallback(async (号 = 板号) => {
    try {
      const v = await 取(`/唤醒湾/核证?板号=${encodeURIComponent(号)}`);
      set核(v);
    } catch (e) {
      setErr(解析错(e));
    }
  }, [板号]);

  useEffect(() => {
    取("/唤醒湾/夹具").then(set夹具).catch(() => {});
  }, []);
  useEffect(() => { 重载(板号); }, [板号, 重载]);

  const 动作 = async (名, path, body, 提示) => {
    setErr(null);
    setMsg("");
    set忙(名);
    try {
      const r = await 递(path, body);
      setMsg(提示(r));
      await 重载();
      return r;
    } catch (e) {
      setErr(解析错(e));
      await 重载();
      throw e;
    } finally {
      set忙("");
    }
  };

  const 休眠 = () => 动作("休眠", "/唤醒湾/休眠", { 板号 }, (r) =>
    `板卡 ${r.板号} 已进入休眠窗：休眠灯亮，钉住水位摘要 ${r.水位摘要.slice(0, 12)}…，占线 ${r.占线数} 条（占用列保持水位）。`);

  const 唤醒 = () => 动作("唤醒", "/唤醒湾/唤醒", { 板号 }, (r) =>
    `同票唤醒完成：票 ${r.票号}，持有证 ${r.持有证数}、作废证 ${r.作废证数}，核对位通过。`);

  const 正例一键 = async () => {
    setErr(null); setMsg(""); set忙("正例");
    try {
      await 递("/演示/复位", {});
      await 递("/会话廊/开", { 外设号: "外设闪存" });
      const sl = await 递("/唤醒湾/休眠", { 板号: "板甲" });
      const w = await 递("/唤醒湾/唤醒", { 板号: "板甲" });
      set板号("板甲");
      await 重载("板甲");
      setMsg(`正例走完：占线 1 条 → 休眠（水位 ${sl.水位摘要.slice(0, 10)}…）→ 同票唤醒（${w.持有证数} 张持有证，票 ${w.票号}），占用列与恢复证同向。`);
    } catch (e) {
      setErr(解析错(e));
      await 重载();
    } finally {
      set忙("");
    }
  };

  const bd = 核?.板卡?.[0];
  const 切列 = bd?.占用列 || [];
  const 漂错 = bd?.漂错 || [];
  const 证据 = bd?.恢复证据 || [];
  const 通 = bd?.核对位;
  const 休眠中 = bd?.休眠态 === "休眠中";

  return (
    <div className="湾">
      <h1 className="题">唤醒湾</h1>
      <p className="述">
        板卡休眠再唤醒：唤醒前有效占线必须核回<b>持有恢复证</b>或<b>显式作废证</b>。
        本湾全局贯彻<b>同票唤醒臂</b>——唤醒与占线恢复证据同笔同票，揭证后再读占用整拒；
        无证漂空闲 / 假占用即红，落错码 <code>唤醒占线漂</code>。休眠灯与占用列分列。
      </p>

      {err && (
        <pre className="码 湾错">
          {err.错码 ? `错码：${err.错码}\n` : ""}{err.消息}
        </pre>
      )}
      {msg && <pre className="码 湾讯">{msg}</pre>}

      <section className="湾控">
        <div className="湾板选">
          {板列表.map((号) => (
            <button
              key={号}
              className={号 === 板号 ? "湾板钮 亮选" : "湾板钮"}
              onClick={() => set板号(号)}
            >
              {号}
            </button>
          ))}
        </div>
        <div className="行">
          <button className="次" disabled={!!忙} onClick={休眠}>
            {忙 === "休眠" ? "休眠中…" : "① 进休眠（钉水位）"}
          </button>
          <button className="主钮" disabled={!!忙} onClick={唤醒}>
            {忙 === "唤醒" ? "同票唤醒中…" : "② 同票唤醒（揭证再读）"}
          </button>
          <button className="次" disabled={!!忙} onClick={正例一键}>
            {忙 === "正例" ? "正例演练中…" : "正例一键：占线→休眠→唤醒"}
          </button>
          <button className="次" onClick={() => 重载()}>刷新核证</button>
        </div>
        {夹具 && (
          <p className="湾夹">
            夹具分册：<b>{夹具.同票夹}</b> {夹具.同票文件.length} 件（正例）·
            <b>{夹具.缺口夹}</b> {夹具.缺口文件.length} 件（负例/收口）；
            断言分册 <code>test_唤醒同票.py</code> / <code>test_唤醒缺口.py</code>
          </p>
        )}
      </section>

      {bd && (
        <>
          <section className="湾态条">
            <div className={`湾灯 ${休眠中 ? "灯亮" : "灯灭"}`} aria-label="休眠灯">
              <span className="湾灯珠" />
              <div>
                <div className="湾灯名">休眠灯</div>
                <div className="湾灯态">{bd.休眠灯} · {bd.休眠态}</div>
              </div>
            </div>
            <div className="湾态项">
              <span className="湾态k">板号</span><b>{bd.板号}</b>
            </div>
            <div className="湾态项">
              <span className="湾态k">水位摘要</span><code>{bd.世代摘要?.水位摘要 || "—"}</code>
            </div>
            <div className="湾态项">
              <span className="湾态k">世代对拍</span>
              {芯片(bd.世代摘要?.全部对拍 ? "一致" : "不符", bd.世代摘要?.全部对拍 ? "芯通" : "芯断")}
            </div>
            <div className="湾态项">
              <span className="湾态k">恢复证据</span>
              <b>{bd.恢复证据有无 ? `${bd.恢复证据数} 张（持 ${bd.持有证数} / 废 ${bd.作废证数}）` : "无"}</b>
            </div>
            <div className="湾态项">
              <span className="湾态k">唤醒核对位</span>
              {芯片(通 ? "核对位通过" : "核对位失败",通 ? "芯通" : "芯断")}
            </div>
            <div className="湾态项">
              <span className="湾态k">漂错码</span>
              {漂错.length
                ? <span className="湾芯 芯断">唤醒占线漂 × {漂错.length}</span>
                : <span className="湾芯 芯通">无 唤醒占线漂</span>}
            </div>
          </section>

          <h2 className="题 湾小标题">占用列 × 恢复证（揭证后再读 · 按线同向）</h2>
          <div className="表壳">
            <table className="表 湾表">
              <thead>
                <tr>
                  <th>总线键</th>
                  <th>休眠灯</th>
                  <th>占用列</th>
                  <th>持有租约</th>
                  <th>世代(水位→现行)</th>
                  <th>恢复证</th>
                  <th>证可查</th>
                  <th>同向</th>
                  <th>切开结论</th>
                </tr>
              </thead>
              <tbody>
                {切列.map((r) => (
                  <tr key={r.总线键} className={r.同向 ? "" : "湾行断"}>
                    <td>{r.总线键}</td>
                    <td>
                      <span className={`湾灯小字 ${r.休眠灯 === "亮" ? "灯亮字" : "灯灭字"}`}>
                        ● {r.休眠灯}
                      </span>
                    </td>
                    <td>
                      <span className={`湾芯 ${r.占用态 === "占用" ? "芯占" : "芯闲"}`}>{r.占用态}</span>
                    </td>
                    <td className="湾 mono">{r.持有租约 || "—"}</td>
                    <td className="mono">{r.水位世代 ?? "—"} → {r.现行世代 ?? "—"}
                      {r.世代对拍 ? " ✓" : " ✗"}
                    </td>
                    <td className="湾 mono">
                      {r.恢复证据号
                        ? <span title={r.世代摘要}>{r.恢复证据态} {r.恢复证据号.slice(-6)}</span>
                        : <span className="湾淡">无证</span>}
                    </td>
                    <td>{r.恢复证据可查 ? "是" : "否"}</td>
                    <td>{r.同向
                      ? <span className="湾芯 芯通">同向</span>
                      : <span className="湾芯 芯断">漂移</span>}</td>
                    <td className="湾结论">{r.结论}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h2 className="题 湾小标题">唤醒证据簿（同票落账）</h2>
          {证据.length ? (
            <div className="表壳">
              <table className="表 湾表">
                <thead>
                  <tr><th>证据号</th><th>唤醒票号</th><th>总线键</th><th>租约号</th><th>世代</th><th>世代摘要</th><th>证据态</th><th>落点占用态</th><th>记时</th></tr>
                </thead>
                <tbody>
                  {证据.map((e) => (
                    <tr key={e.证据号}>
                      <td className="mono">{e.证据号}</td>
                      <td className="mono">{e.票号}</td>
                      <td>{e.总线键}</td>
                      <td className="mono">{e.租约号}</td>
                      <td>{e.世代}</td>
                      <td className="mono">{e.世代摘要}</td>
                      <td><span className={`湾芯 ${e.证据态 === "持有证" ? "芯通" : "芯废"}`}>{e.证据态}</span></td>
                      <td>{e.落点占用态}</td>
                      <td className="mono">{e.记时}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="空">本板尚无唤醒证据（未完成同票唤醒，或唤醒被整拒回滚）。</p>}

          <h2 className="题 湾小标题">唤醒占线漂错码账（与核对位同屏）</h2>
          {漂错.length ? (
            <div className="表壳">
              <table className="表 湾表">
                <thead><tr><th>冲突号</th><th>总线键</th><th>错码</th><th>胜出租约</th><th>记时</th></tr></thead>
                <tbody>
                  {漂错.map((d) => (
                    <tr key={d.冲突号} className="湾行断">
                      <td className="mono">{d.冲突号}</td>
                      <td>{d.总线键}</td>
                      <td><span className="湾芯 芯断">{d.错码}</span></td>
                      <td className="mono">{d.胜出租约 || "—"}</td>
                      <td className="mono">{d.记时}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="空">无 <code>唤醒占线漂</code> 错码记录。负例可在分册测试 / 唤醒缺口夹中复现。</p>}
        </>
      )}
    </div>
  );
}
