import React, { useEffect, useState } from "react";
import { 取 } from "../api.js";
import "./唤醒湾.css";

export default function 总线验() {
  const [v, setV] = useState(null);
  const [err, setErr] = useState("");
  const reload = () => 取("/总线验").then(setV).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { reload(); }, []);
  const 唤醒核 = v?.唤醒核;

  return (
    <div>
      <h1 className="题">总线验</h1>
      <p className="述">
        占用态、开会话、有效租约三方同票；另核唤醒湾同票恢复：按板号交回占用态、
        恢复证据有无、世代摘要与核对位，<code>唤醒占线漂</code> 错码与核对位同屏。
      </p>
      <div className="行"><button className="次" onClick={reload}>重新核证</button></div>
      {err && <pre className="码">{err}</pre>}
      {v && (
        <>
          <p className={v.核对位 ? "通" : "断"}>{v.核对位 ? "主链核对位通过" : "主链核对位失败"}</p>
          <div className="格">
            <div className="格项"><b>{v.占用总线数}</b><span>占用总线数</span></div>
            <div className="格项"><b>{v.开会话数}</b><span>开会话数</span></div>
            <div className="格项"><b>{v.有效租约数}</b><span>有效租约数</span></div>
          </div>
          {!!v.问题?.length && <pre className="码">{v.问题.join("\n")}</pre>}

          <h2 className="题" style={{ fontSize: "1.2rem", marginTop: "1.4rem" }}>唤醒核（{v.唤醒臂 || "同票唤醒臂"}）</h2>
          <p className={v.唤醒核对位 ? "通" : "断"}>
            唤醒核对位：{v.唤醒核对位 ? "通过——占用列与恢复证同向、世代对拍" : "失败——存在无证漂闲/假占用/世代不符"}
            ；唤醒占线漂错码 {v.唤醒漂错数} 条。
          </p>
          <div className="格">
            <div className="格项"><b>{唤醒核?.板卡?.length ?? 0}</b><span>核证板卡</span></div>
            <div className="格项"><b>{唤醒核?.板卡?.reduce((n, b) => n + b.恢复证据数, 0) ?? 0}</b><span>恢复证据</span></div>
            <div className="格项"><b>{v.唤醒漂错数}</b><span>唤醒占线漂错码</span></div>
          </div>
          {!!唤醒核?.问题?.length && <pre className="码 湾错">{唤醒核.问题.join("\n")}</pre>}
          {唤醒核?.板卡?.map((b) => (
            <div key={b.板号} className="湾控" style={{ marginTop: "0.8rem" }}>
              <div className="行" style={{ justifyContent: "space-between" }}>
                <strong>{b.板号}　休眠灯：
                  <span className={`湾灯小字 ${b.休眠灯 === "亮" ? "灯亮字" : "灯灭字"}`}>● {b.休眠灯}（{b.休眠态}）</span>
                </strong>
                <span className={`湾芯 ${b.核对位 ? "芯通" : "芯断"}`}>{b.核对位 ? "板核对位通过" : "板核对位失败"}</span>
              </div>
              <div className="行" style={{ gap: "0.5rem", marginTop: "0.5rem" }}>
                <span className={`湾芯 ${b.恢复证据有无 ? "芯通" : "芯闲"}`}>
                  恢复证据 {b.恢复证据数}（持 {b.持有证数}/废 {b.作废证数}）
                </span>
                <span className={`湾芯 ${b.世代摘要?.全部对拍 ? "芯通" : "芯断"}`}>
                  世代对拍 {b.世代摘要?.全部对拍 ? "一致" : "不符"}
                </span>
                {b.漂错?.length > 0
                  ? <span className="湾芯 芯断">唤醒占线漂 × {b.漂错.length}</span>
                  : <span className="湾芯 芯通">无漂错</span>}
              </div>
              <div className="表壳" style={{ marginTop: "0.6rem" }}>
                <table className="表">
                  <thead><tr><th>总线键</th><th>占用态</th><th>水位世代</th><th>现行世代</th><th>对拍</th><th>恢复证</th><th>同向</th><th>结论</th></tr></thead>
                  <tbody>
                    {b.占用列.map((r) => (
                      <tr key={r.总线键} className={r.同向 ? "" : "湾行断"}>
                        <td>{r.总线键}</td>
                        <td>{r.占用态}</td>
                        <td>{r.水位世代 ?? "—"}</td>
                        <td>{r.现行世代 ?? "—"}</td>
                        <td>{r.世代对拍 ? "✓" : "✗"}</td>
                        <td>{r.恢复证据号 ? `${r.恢复证据态} ${r.恢复证据号.slice(-6)}` : "无证"}</td>
                        <td>{r.同向 ? "同向" : "漂移"}</td>
                        <td>{r.结论}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!!b.漂错?.length && (
                <pre className="码 湾错">{b.漂错.map((d) => `${d.记时} ${d.总线键} 错码=${d.错码} 租约=${d.胜出租约 || ""}`).join("\n")}</pre>
              )}
            </div>
          ))}
        </>
      )}
    </div>
  );
}
