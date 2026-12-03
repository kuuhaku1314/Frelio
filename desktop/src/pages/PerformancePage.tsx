import { useState } from "react";
import type { PerformanceData } from "../types/frelio";
import { Badge } from "../components/ui/Primitives";

type PerfTab = "chains" | "native4k" | "models" | "playback";

const TABS: Array<{ key: PerfTab; label: string }> = [
  { key: "chains", label: "常用组合" },
  { key: "native4k", label: "原生 4K" },
  { key: "models", label: "单个模型" },
  { key: "playback", label: "实播记录" },
];

export function PerformancePage({ data }: { data: PerformanceData | null }) {
  const [tab, setTab] = useState<PerfTab>("chains");

  if (!data) {
    return (
      <div className="mx-auto max-w-[960px] px-7 py-6">
        <h1 className="text-[20px] font-semibold tracking-tight text-[#F4F4F5]">性能参考</h1>
        <p className="mt-4 text-[13px] text-[#84848C]">无法读取随附的性能参考数据。</p>
      </div>
    );
  }

  const section = data[tab];

  return (
    <div className="mx-auto max-w-[960px] space-y-5 px-7 py-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[20px] font-semibold tracking-tight text-[#F4F4F5]">性能参考</h1>
        <Badge tone="neutral" mono className="py-1 px-2.5 text-[11px]">
          {data.conditions}
        </Badge>
      </div>

      {/* Segmented Switch */}
      <div className="inline-flex rounded-xl border border-white/[0.08] bg-[#141414] p-1">
        {TABS.map((t) => {
          const active = tab === t.key;
          return (
            <button
              key={t.key}
              type="button"
              onClick={() => setTab(t.key)}
              className={`rounded-lg px-3.5 py-1.5 text-[12.5px] transition-all cursor-pointer ${
                active
                  ? "bg-[#2A2A2A] text-[#F4F4F5] font-medium shadow-sm"
                  : "text-[#8A8A92] hover:text-[#D4D4D8]"
              }`}
            >
              {t.label}
            </button>
          );
        })}
      </div>

      <p className="text-[12.5px] leading-relaxed text-[#8E8E96]">{section.note}</p>

      {/* Clean Codex-style horizontal-rule tables */}
      <div className="space-y-6 pb-4">
        {section.groups.map((group, gIdx) => (
          <div key={gIdx} className="space-y-2.5">
            <div>
              <h2 className="text-[14px] font-semibold text-[#ECECEC]">{group.title}</h2>
              {group.note && <p className="mt-0.5 text-[12px] text-[#7E7E86]">{group.note}</p>}
            </div>

            <div className="overflow-hidden rounded-xl border border-white/[0.08] bg-[#1E1E1E]">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-[#161616]">
                    {group.columns.map((col, cIdx) => (
                      <th
                        key={cIdx}
                        className={`px-4 py-2.5 text-[11.5px] font-medium text-[#84848C] ${
                          cIdx > 0 ? "text-right" : "text-left"
                        }`}
                      >
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.055]">
                  {group.rows.map((row, rIdx) => (
                    <tr
                      key={rIdx}
                      className="transition-colors hover:bg-white/[0.03]"
                    >
                      {row.map((cell, cIdx) => {
                        let text = String(cell);
                        if (typeof cell === "number") {
                          if (cIdx === 2) text = cell.toFixed(2);
                          else if (cIdx >= 3) text = cell.toFixed(1);
                          else if (!Number.isInteger(cell)) text = cell.toFixed(2);
                        }
                        let colorClass = "text-[#E4E4E7]";
                        if (cIdx === 3 && group.throughput && typeof cell === "number" && typeof row[1] === "number") {
                          colorClass = cell < row[1] ? "text-[#FBBF24] font-semibold" : "text-[#6EC2FF] font-semibold";
                        }
                        return (
                          <td
                            key={cIdx}
                            className={`px-4 py-2.5 ${
                              cIdx > 0
                                ? `text-right font-mono-num text-[12.5px] ${colorClass}`
                                : "text-left text-[13px] text-[#ECECEC]"
                            }`}
                          >
                            {text}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
