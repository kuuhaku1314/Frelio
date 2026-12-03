import { useEffect, useState } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { invoke } from "@tauri-apps/api/core";
import { Minus, Square, Copy, X } from "lucide-react";

export function TitleBar({
  livePlayer,
  onRequestClose,
}: {
  livePlayer: string | null;
  onRequestClose: () => void;
}) {
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    let unlisten: (() => void) | undefined;
    try {
      const win = getCurrentWindow();
      win.isMaximized().then(setMaximized).catch(() => {});
      win
        .onResized(() => {
          win.isMaximized().then(setMaximized).catch(() => {});
        })
        .then((fn) => {
          unlisten = fn;
        })
        .catch(() => {});
    } catch {
      // outside Tauri runtime
    }
    return () => {
      unlisten?.();
    };
  }, []);

  const handleMinimizeToTray = () => {
    invoke("hide_to_tray").catch(() => {
      getCurrentWindow().minimize().catch(() => {});
    });
  };

  const handleToggleMaximize = () => {
    getCurrentWindow().toggleMaximize().catch(() => {});
  };

  return (
    <header
      data-tauri-drag-region
      className="flex h-[38px] shrink-0 items-center justify-between bg-[#111111] pl-3.5 pr-0 select-none"
    >
      {/* Left drag area + subtle brand lockup */}
      <div data-tauri-drag-region className="flex items-center gap-2.5">
        <div
          data-tauri-drag-region
          className="flex h-[20px] w-[20px] items-center justify-center rounded-[5px] bg-[#1E1E1E] border border-white/[0.08]"
        >
          <svg width="11" height="11" viewBox="0 0 14 14" fill="none">
            <rect x="2" y="1.5" width="10" height="2.4" rx="0.6" fill="#56B4FF" />
            <rect x="2" y="1.5" width="2.5" height="11" rx="0.6" fill="#56B4FF" />
            <rect x="2" y="6" width="7.4" height="2.3" rx="0.6" fill="#56B4FF" />
          </svg>
        </div>
        <span data-tauri-drag-region className="text-[12.5px] font-semibold tracking-tight text-[#E4E4E7]">
          Frelio
        </span>
        {livePlayer && (
          <span
            data-tauri-drag-region
            className="ml-1 inline-flex items-center gap-1.5 rounded-full bg-[#34D399]/[0.12] border border-[#34D399]/[0.24] px-2 py-0.5 text-[10.5px] font-medium text-[#4ADE80]"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-[#4ADE80] animate-pulse" />
            {livePlayer} 增强中
          </span>
        )}
      </div>

      {/* Right native-feeling Windows window controls */}
      <div className="flex h-full items-center">
        <button
          type="button"
          title="最小化到系统托盘"
          onClick={handleMinimizeToTray}
          className="flex h-full w-[44px] items-center justify-center text-[#9A9AA2] transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
        >
          <Minus size={14} strokeWidth={1.75} />
        </button>
        <button
          type="button"
          title={maximized ? "还原窗口" : "最大化"}
          onClick={handleToggleMaximize}
          className="flex h-full w-[44px] items-center justify-center text-[#9A9AA2] transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
        >
          {maximized ? <Copy size={12} strokeWidth={1.75} /> : <Square size={12} strokeWidth={1.75} />}
        </button>
        <button
          type="button"
          title="退出 Frelio"
          onClick={onRequestClose}
          className="flex h-full w-[46px] items-center justify-center text-[#9A9AA2] transition-colors hover:bg-[#E11D48] hover:text-white cursor-pointer"
        >
          <X size={14} strokeWidth={1.85} />
        </button>
      </div>
    </header>
  );
}
