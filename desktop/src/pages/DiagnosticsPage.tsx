import { Copy, FolderOpen, RefreshCw } from "lucide-react";

interface DiagnosticsPageProps {
  text: string;
  loading: boolean;
  onRefresh: () => void;
  onCopy: () => void;
  onOpenDataDir: () => void;
}

export function DiagnosticsPage({
  text,
  loading,
  onRefresh,
  onCopy,
  onOpenDataDir,
}: DiagnosticsPageProps) {
  return (
    <div className="flex h-full flex-col px-7 py-6">
      <div className="flex items-center justify-between gap-3 pb-4">
        <div>
          <h1 className="text-[20px] font-semibold tracking-tight text-[#F4F4F5]">诊断</h1>
          <p className="mt-0.5 text-[12.5px] text-[#7E7E86]">
            CUDA 运行库、原生滤镜日志与实时状态快照
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#232323] px-3 py-1.5 text-[12px] font-medium text-[#DCDCE0] transition-colors hover:bg-[#2C2C2C] cursor-pointer"
          >
            <RefreshCw size={12} className={loading ? "animate-spin" : ""} /> 刷新
          </button>
          <button
            type="button"
            onClick={onCopy}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#F4F4F5] px-3 py-1.5 text-[12px] font-medium text-[#111111] transition-colors hover:bg-white cursor-pointer"
          >
            <Copy size={12} /> 复制诊断
          </button>
          <button
            type="button"
            onClick={onOpenDataDir}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#232323] px-3 py-1.5 text-[12px] font-medium text-[#DCDCE0] transition-colors hover:bg-[#2C2C2C] cursor-pointer"
          >
            <FolderOpen size={12} /> 打开数据目录
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-auto rounded-xl border border-white/[0.08] bg-[#131313] p-4 select-text">
        <pre className="whitespace-pre-wrap break-all font-mono-num text-[12px] leading-relaxed text-[#CFCFD6]">
          {text || "正在读取诊断信息…"}
        </pre>
      </div>
    </div>
  );
}
