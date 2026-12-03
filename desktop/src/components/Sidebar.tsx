import { Activity, Gauge, Home, Layers, Settings } from "lucide-react";
import type { PageKey } from "../types/frelio";

interface SidebarProps {
  current: PageKey;
  onSelect: (page: PageKey) => void;
  pipelinesDirty: boolean;
  globalEnabled: boolean;
  filterReady: boolean;
  livePlayer: string | null;
}

const PRIMARY_ITEMS: Array<{ key: PageKey; label: string; icon: typeof Home }> = [
  { key: "home", label: "主页", icon: Home },
  { key: "pipelines", label: "处理流程", icon: Layers },
  { key: "performance", label: "性能参考", icon: Gauge },
];

const SECONDARY_ITEMS: Array<{ key: PageKey; label: string; icon: typeof Activity }> = [
  { key: "diag", label: "诊断", icon: Activity },
  { key: "settings", label: "设置", icon: Settings },
];

export function Sidebar({
  current,
  onSelect,
  pipelinesDirty,
  globalEnabled,
  filterReady,
  livePlayer,
}: SidebarProps) {
  const renderItem = (item: { key: PageKey; label: string; icon: typeof Home }) => {
    const Icon = item.icon;
    const active = current === item.key;
    const showDot = item.key === "pipelines" && pipelinesDirty;

    return (
      <button
        key={item.key}
        type="button"
        onClick={() => onSelect(item.key)}
        className={`group flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[7px] text-[13px] transition-colors cursor-pointer ${
          active
            ? "bg-[#262626] text-[#F4F4F5] font-medium"
            : "text-[#9A9AA2] hover:bg-white/[0.045] hover:text-[#E4E4E7]"
        }`}
      >
        <Icon
          size={15}
          strokeWidth={active ? 2 : 1.75}
          className={`shrink-0 transition-colors ${
            active ? "text-[#F4F4F5]" : "text-[#7A7A82] group-hover:text-[#B4B4BC]"
          }`}
        />
        <span className="flex-1 truncate text-left">{item.label}</span>
        {showDot && (
          <span
            title="有未保存的修改"
            className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#F59E0B] shadow-[0_0_6px_rgba(245,158,11,0.75)]"
          />
        )}
      </button>
    );
  };

  return (
    <aside className="flex w-[204px] shrink-0 flex-col justify-between bg-[#111111] px-2.5 pb-3 pt-2">
      <div>
        <div className="px-2.5 pb-2 pt-0.5 text-[11px] font-medium tracking-wide text-[#5C5C64]">
          工作台
        </div>
        <nav className="space-y-0.5">{PRIMARY_ITEMS.map(renderItem)}</nav>
      </div>

      <div className="space-y-2">
        <div className="h-px bg-white/[0.06] mx-1.5" />
        <nav className="space-y-0.5">{SECONDARY_ITEMS.map(renderItem)}</nav>

        {/* Subtle Codex-style bottom status pill */}
        <div className="mt-2 rounded-xl border border-white/[0.06] bg-[#161616] px-3 py-2">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] text-[#7A7A82]">增强引擎</span>
            <span className="inline-flex items-center gap-1.5 text-[11px] font-medium">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  !globalEnabled
                    ? "bg-[#64646C]"
                    : livePlayer
                    ? "bg-[#4ADE80] animate-pulse"
                    : filterReady
                    ? "bg-[#4ADE80]"
                    : "bg-[#F59E0B]"
                }`}
              />
              <span
                className={
                  !globalEnabled
                    ? "text-[#7A7A82]"
                    : livePlayer || filterReady
                    ? "text-[#D4D4D8]"
                    : "text-[#FBBF24]"
                }
              >
                {!globalEnabled
                  ? "已暂停"
                  : livePlayer
                  ? `${livePlayer} 活跃`
                  : filterReady
                  ? "待命就绪"
                  : "待注册滤镜"}
              </span>
            </span>
          </div>
        </div>
      </div>
    </aside>
  );
}
