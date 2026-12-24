import { useState } from "react";
import type { PerformanceData } from "../types/frelio";
import { Badge } from "../components/ui/Primitives";

type PerfTab = Exclude<keyof PerformanceData, "conditions">;

const TABS: Array<{ key: PerfTab; label: string }> = [
  { key: "scheduling", label: "4K120 实播" },
  { key: "playback", label: "4K60 实播" },
  { key: "native4k", label: "原生 4K" },
  { key: "chains", label: "组合吞吐" },
  { key: "models", label: "单项吞吐" },
];

function formatCell(value: string | number, column: string) {
  if (typeof value === "string") return value;
  if (/fps/i.test(column)) {
    if (column.includes("目标")) return String(value);
    return value.toFixed(column.includes("吞吐") ? 1 : 2);
  }
  if (/ms/i.test(column)) return value.toFixed(2);
  if (/%|％|功耗|\bW\b/i.test(column)) return value.toFixed(1);
  return String(value);
}

export function PerformancePage({ data }: { data: PerformanceData | null }) {
  const [tab, setTab] = useState<PerfTab>("scheduling");

  if (!data) {
    return (
      <div className="mx-auto max-w-[960px] px-7 py-6">
        <h1 className="text-[20px] font-semibold tracking-tight text-[#F4F4F5]">性能参考</h1>
        <p className="mt-4 text-[13px] text-[#84848C]">无法读取随附的性能参考数据。</p>
      </div>
    );
  }

  const tabs = TABS.filter((item) => data[item.key]);
  const selected = data[tab] ? tab : tabs[0]?.key;
  const section = data[selected] ?? data.chains;

  return (
    <div className="mx-auto max-w-[960px] space-y-5 px-7 py-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[20px] font-semibold tracking-tight text-[#F4F4F5]">性能参考</h1>
        <Badge tone="neutral" mono className="py-1 px-2.5 text-[11px]">
          {section.conditions ?? data.conditions}
        </Badge>
      </div>

      {/* Segmented Switch */}
      <div role="group" aria-label="性能参考项目" className="inline-flex max-w-full flex-wrap rounded-xl border border-white/[0.08] bg-[#141414] p-1">
        {tabs.map((t) => {
          const active = selected === t.key;
          return (
            <button
              key={t.key}
              type="button"
              aria-pressed={active}
              onClick={() => setTab(t.key)}
              className={`whitespace-nowrap rounded-lg px-3.5 py-1.5 text-[12.5px] transition-colors cursor-pointer ${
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

      <div className="space-y-1.5">
        {section.summary && (
          <p className="text-[15px] font-semibold text-[#6EC2FF]">{section.summary}</p>
        )}
        <p className="whitespace-pre-line text-[12.5px] leading-relaxed text-[#A1A1AA]">{section.note}</p>
      </div>

      <div className="space-y-6 pb-4">
        {section.groups.map((group, gIdx) => (
          <div key={gIdx} className="space-y-2.5">
            <div>
              <h2 className="text-[14px] font-semibold text-[#ECECEC]">{group.title}</h2>
              {group.note && <p className="mt-1 text-[12px] leading-relaxed text-[#94949C]">{group.note}</p>}
            </div>

            <div className="overflow-x-auto rounded-xl border border-white/[0.08] bg-[#1E1E1E]">
              <table aria-label={group.title} className="w-full border-collapse text-left">
                <thead>
                  <tr className="border-b border-white/[0.08] bg-[#161616]">
                    {group.columns.map((col, cIdx) => (
                      <th
                        key={cIdx}
                        scope="col"
                        className={`whitespace-nowrap px-4 py-2.5 text-[11.5px] font-medium text-[#9999A2] ${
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
                        const column = group.columns[cIdx] ?? "";
                        let colorClass = "text-[#E4E4E7]";
                        if (group.throughput && column.includes("吞吐")) {
                          const target = Number(row[group.columns.findIndex((name) => name.includes("目标"))]);
                          if (target > 0 && String(cell).trim() && Number.isFinite(Number(cell))) {
                            colorClass = Number(cell) < target ? "text-[#FBBF24] font-semibold" : "text-[#6EC2FF] font-semibold";
                          }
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
                            {formatCell(cell, column)}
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
