import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { AlertCircle, CheckCircle2 } from "lucide-react";
import type { BootstrapPayload, FrelioDocument, PageKey, TelemetryPayload } from "./types/frelio";
import {
  changeFilterRegistration,
  copyToClipboard,
  fetchBootstrap,
  fetchDiagnostics,
  getLivePlayback,
  getStartupEnabled,
  openLocalPath,
  pollTelemetry,
  reloadRules,
  saveRules,
  setActivePipeline,
  setGlobalEnabled,
  setStartupEnabled,
  updateSetting,
} from "./lib/bridge";
import { TitleBar } from "./components/TitleBar";
import { Sidebar } from "./components/Sidebar";
import { Modal } from "./components/ui/Primitives";
import { HomePage } from "./pages/HomePage";
import { PipelinesPage } from "./pages/PipelinesPage";
import { PerformancePage } from "./pages/PerformancePage";
import { SettingsPage } from "./pages/SettingsPage";
import { DiagnosticsPage } from "./pages/DiagnosticsPage";

type PendingLeave = { type: "page"; target: PageKey } | { type: "exit" } | null;

// Tauri may reorder JSON object keys. Array order still determines pipeline priority and execution.
function pipelineSignature(doc: FrelioDocument) {
  return JSON.stringify(doc.pipelines, (_, value) => {
    if (value === null || typeof value !== "object" || Array.isArray(value)) return value;
    return Object.fromEntries(Object.keys(value).sort().map((key) => [key, value[key]]));
  });
}

function finishFieldEdit() {
  const field = document.activeElement;
  if (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) {
    flushSync(() => field.blur());
  }
}

export function App() {
  const [page, setPage] = useState<PageKey>("home");
  const [boot, setBoot] = useState<BootstrapPayload | null>(null);
  const [bootError, setBootError] = useState("");
  const [draftDoc, setDraftDoc] = useState<FrelioDocument | null>(null);
  const [telemetry, setTelemetry] = useState<TelemetryPayload>({
    potplayer: {},
    mpv: {},
    filter_ready: false,
    filter_note: "",
  });
  const [startupEnabled, setStartupState] = useState(false);
  const [diagText, setDiagText] = useState("");
  const [diagLoading, setDiagLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const liveDraft = useRef(draftDoc);
  liveDraft.current = draftDoc;
  const [pendingLeave, setPendingLeave] = useState<PendingLeave>(null);
  const [reloadConfirmOpen, setReloadConfirmOpen] = useState(false);

  const [toast, setToast] = useState<{ text: string; tone: "ok" | "error" } | null>(null);
  const toastTimer = useRef<number | null>(null);

  const showToast = useCallback((text: string, tone: "ok" | "error" = "ok") => {
    setToast({ text, tone });
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), tone === "error" ? 4200 : 2200);
  }, []);

  const isDirty = useMemo(() => {
    if (!boot || !draftDoc) return false;
    return (
      pipelineSignature(draftDoc) !== pipelineSignature(boot.doc) ||
      draftDoc.active_pipeline !== boot.doc.active_pipeline
    );
  }, [boot, draftDoc]);

  const isDirtyRef = useRef(isDirty);
  isDirtyRef.current = isDirty;

  // Load the saved document and the initial playback state together.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [data, startup] = await Promise.all([
          fetchBootstrap(),
          getStartupEnabled().catch(() => false),
        ]);
        if (cancelled) return;
        setBoot(data);
        setDraftDoc(structuredClone(data.doc));
        setTelemetry({
          potplayer: data.telemetry.potplayer,
          mpv: data.telemetry.mpv,
          filter_ready: data.filter_ready,
          filter_note: data.filter_note,
          renderer: data.renderer,
        });
        setStartupState(startup);
      } catch (err) {
        if (!cancelled) {
          setBootError(err instanceof Error ? err.message : String(err));
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  // Allow only one outstanding poll while the bridge is busy (e.g. during registration).
  useEffect(() => {
    if (!boot) return;
    let active = true;
    let timer: number;
    const tick = async () => {
      try {
        const next = await pollTelemetry();
        if (!active) return;
        setTelemetry(next);
        const vk = next.rifecpp;
        if (vk && !vk.pending && boot.hardware.backends.rifecpp?.pending) {
          setBoot((prev) => {
            if (!prev) return prev;
            const backends = { ...prev.hardware.backends, rifecpp: vk };
            return { ...prev, hardware: { ...prev.hardware, backends } };
          });
        }
      } catch {
        // silent retry next tick
      } finally {
        if (active) timer = window.setTimeout(tick, 1000);
      }
    };
    timer = window.setTimeout(tick, 1000);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [boot]);

  const handleRequestClose = useCallback(() => {
    finishFieldEdit();
    if (isDirtyRef.current || savingRef.current) {
      setPendingLeave({ type: "exit" });
      invoke("show_main_window").catch(() => {});
    } else {
      invoke("exit_app").catch(() => {});
    }
  }, []);

  useEffect(() => {
    let active = true;
    let unlisten: (() => void) | undefined;
    listen("frelio://request-close", handleRequestClose)
      .then((fn) => {
        if (!active) { fn(); return; }
        unlisten = fn;
        return invoke("close_listener_ready");
      })
      .catch(() => {});
    return () => {
      active = false;
      unlisten?.();
    };
  }, [handleRequestClose]);

  const refreshDiagnostics = useCallback(async () => {
    setDiagLoading(true);
    try {
      const res = await fetchDiagnostics();
      setDiagText(res.text);
    } catch (err) {
      setDiagText(`诊断信息读取失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setDiagLoading(false);
    }
  }, []);

  useEffect(() => {
    if (page === "diag" && boot) {
      refreshDiagnostics();
    }
  }, [page, boot, refreshDiagnostics]);

  // Save draft pipelines atomically via Python Policy validation
  const handleSaveDraft = useCallback(async (): Promise<boolean> => {
    finishFieldEdit();
    if (savingRef.current) return false;
    const submitted = liveDraft.current;
    if (!submitted || !isDirtyRef.current) return true;
    savingRef.current = true;
    setSaving(true);
    try {
      const res = await saveRules(submitted);
      if (res.ok && res.doc) {
        // Advance the saved baseline. Edits made while this request was in flight stay in the draft.
        setBoot((prev) => (prev ? { ...prev, doc: res.doc! } : prev));
        const upToDate = liveDraft.current === submitted;
        showToast(upToDate ? "已保存处理流程" : "已保存，后续编辑仍在草稿中");
        return upToDate;
      }
      showToast(res.error || "配置校验失败", "error");
      return false;
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "error");
      return false;
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }, [showToast]);

  // Global Ctrl+S shortcut on Pipelines page
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        if (page === "pipelines") {
          e.preventDefault();
          handleSaveDraft();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [page, handleSaveDraft]);

  const handleDiscardDraft = useCallback(() => {
    if (!boot) return;
    setDraftDoc(structuredClone(boot.doc));
    showToast("已放弃未保存的修改");
  }, [boot, showToast]);

  const handleSelectPage = (next: PageKey) => {
    if (next === page) return;
    finishFieldEdit();
    if (page === "pipelines" && (isDirtyRef.current || savingRef.current)) {
      setPendingLeave({ type: "page", target: next });
      return;
    }
    setPage(next);
  };

  const executeReloadFromDisk = async () => {
    setReloadConfirmOpen(false);
    try {
      const res = await reloadRules();
      if (res.ok && res.doc) {
        setBoot((prev) =>
          prev
            ? {
                ...prev,
                doc: res.doc!,
                config_error: res.config_error || "",
                models: res.models || prev.models,
              }
            : prev
        );
        setDraftDoc(structuredClone(res.doc));
        showToast("已重新读取磁盘配置");
      } else {
        showToast(res.error || "重新读取失败", "error");
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "error");
    }
  };

  // Global Home / Settings Actions
  const handleToggleGlobal = async (enabled: boolean) => {
    try {
      const res = await setGlobalEnabled(enabled);
      if (res.ok && res.doc) {
        setBoot((prev) => (prev ? { ...prev, doc: res.doc } : prev));
        setDraftDoc((prev) => (prev ? { ...prev, enabled: res.doc.enabled } : prev));
        showToast(enabled ? "已开启视频增强" : "已暂停视频增强");
      } else {
        showToast(res.error || "更新失败", "error");
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const handleSelectActivePipeline = async (pid: string) => {
    try {
      const res = await setActivePipeline(pid);
      if (res.ok && res.doc) {
        setBoot((prev) => (prev ? { ...prev, doc: res.doc } : prev));
        setDraftDoc((prev) =>
          prev ? { ...prev, active_pipeline: res.doc.active_pipeline } : prev
        );
        showToast("当前执行方式已更新");
      } else {
        showToast(res.error || "更新失败", "error");
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const handleUpdateSetting = async (key: string, value: unknown) => {
    try {
      const res = await updateSetting(key, value);
      if (res.ok && res.settings) {
        setBoot((prev) => (prev ? { ...prev, settings: res.settings } : prev));
        showToast("设置已更新");
      } else {
        showToast(res.error || "设置保存失败", "error");
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const handleToggleStartup = async (enabled: boolean) => {
    try {
      const actual = await setStartupEnabled(enabled);
      setStartupState(actual);
      showToast(actual ? "已开启开机静默启动" : "已关闭开机启动");
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const handleRegisterFilter = async (unregister: boolean) => {
    const label = telemetry.renderer ? "滤镜和渲染器" : "滤镜";
    try {
      const res = await changeFilterRegistration(unregister);
      if (res.ok) {
        if (res.launched) {
          showToast(`等待 Windows 确认${label}${unregister ? "注销" : "注册"}`);
        }
        if (res.filter_note !== undefined) {
          setTelemetry((prev) => ({
            ...prev,
            filter_ready: Boolean(res.filter_ready),
            filter_note: res.filter_note || prev.filter_note,
          }));
        }
      } else {
        showToast(res.error || `${label}操作失败`, "error");
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const handleOpenPath = async (path: string) => {
    try {
      await openLocalPath(path);
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const { activePlayer: livePlayer } = getLivePlayback(telemetry);

  return (
    <div className="flex h-screen w-screen flex-col bg-[#111111] text-[#ECECEC] overflow-hidden">
      <TitleBar livePlayer={livePlayer} onRequestClose={handleRequestClose} />

      <div className="flex min-h-0 flex-1">
        <Sidebar
          current={page}
          onSelect={handleSelectPage}
          pipelinesDirty={isDirty}
          globalEnabled={boot?.doc.enabled !== false}
          filterReady={telemetry.filter_ready && telemetry.renderer?.ready !== false}
          livePlayer={livePlayer}
        />

        {/* Codex-style Inset Rounded Main Workspace Canvas */}
        <main className="relative min-w-0 flex-1 overflow-hidden rounded-tl-[12px] border-l border-t border-white/[0.065] bg-[#181818]">
          {bootError ? (
            <div className="flex h-full flex-col items-center justify-center p-8 text-center">
              <AlertCircle size={28} className="text-[#F87171]" />
              <h2 className="mt-3 text-[15px] font-semibold text-[#F4F4F5]">无法初始化 Frelio 引擎</h2>
              <p className="mt-1.5 max-w-[460px] whitespace-pre-line [overflow-wrap:anywhere] text-[12.5px] leading-5 text-[#B4B4BC] select-text">{bootError}</p>
            </div>
          ) : !boot || !draftDoc ? (
            <div className="flex h-full items-center justify-center text-[13px] text-[#6E6E76]">
              正在加载配置与硬件状态…
            </div>
          ) : (
            <div className="h-full overflow-y-auto">
              {page === "home" && (
                <HomePage
                  boot={boot}
                  telemetry={telemetry}
                  onToggleGlobal={handleToggleGlobal}
                  onSelectActivePipeline={handleSelectActivePipeline}
                  onRegisterFilter={() => handleRegisterFilter(false)}
                />
              )}

              {page === "pipelines" && (
                <PipelinesPage
                  boot={boot}
                  draftDoc={draftDoc}
                  isDirty={isDirty}
                  saving={saving}
                  onChangeDraft={(updater) => setDraftDoc((prev) => (prev ? updater(prev) : prev))}
                  onSave={handleSaveDraft}
                  onDiscard={handleDiscardDraft}
                  onReloadFromDisk={() => {
                    if (isDirty) setReloadConfirmOpen(true);
                    else executeReloadFromDisk();
                  }}
                  onOpenPath={handleOpenPath}
                />
              )}

              {page === "performance" && <PerformancePage data={boot.performance} />}

              {page === "diag" && (
                <DiagnosticsPage
                  text={diagText}
                  loading={diagLoading}
                  onRefresh={refreshDiagnostics}
                  onCopy={async () => {
                    await copyToClipboard(diagText);
                    showToast("已复制诊断信息");
                  }}
                  onOpenDataDir={() => handleOpenPath(boot.paths.data)}
                />
              )}

              {page === "settings" && (
                <SettingsPage
                  boot={boot}
                  telemetry={telemetry}
                  startupEnabled={startupEnabled}
                  onUpdateSetting={handleUpdateSetting}
                  onToggleStartup={handleToggleStartup}
                  onRegisterFilter={handleRegisterFilter}
                  onCopyMpvConfig={async () => {
                    await copyToClipboard(`script="${boot.paths.mpv_script}"`);
                    showToast("已复制 mpv 脚本配置");
                  }}
                  onOpenPath={handleOpenPath}
                />
              )}
            </div>
          )}

          {/* Bottom-Center Floating Toast */}
          {toast && (
            <div
              className={`pointer-events-none fixed left-1/2 z-50 -translate-x-1/2 transition-all ${
                page === "pipelines" && isDirty ? "bottom-[76px]" : "bottom-5"
              }`}
            >
              <div
                className={`animate-slide-up flex items-center gap-2 rounded-xl border px-3.5 py-2 text-[12.5px] font-medium shadow-[0_12px_32px_rgba(0,0,0,0.65)] backdrop-blur-md ${
                  toast.tone === "error"
                    ? "border-[#F87171]/35 bg-[#2A1719]/95 text-[#FCA5A5]"
                    : "border-white/[0.14] bg-[#222222]/95 text-[#F4F4F5]"
                }`}
              >
                {toast.tone === "error" ? (
                  <AlertCircle size={14} className="shrink-0 text-[#F87171]" />
                ) : (
                  <CheckCircle2 size={14} className="shrink-0 text-[#4ADE80]" />
                )}
                <span>{toast.text}</span>
              </div>
            </div>
          )}
        </main>
      </div>

      {/* Unsaved Changes Guard Modal */}
      <Modal
        open={pendingLeave !== null}
        title="存在未保存的修改"
        description="「处理流程」中的草稿尚未写入 rules.json，是否先保存更改？"
        onClose={() => setPendingLeave(null)}
        footer={
          <>
            <button
              type="button"
              onClick={() => setPendingLeave(null)}
              className="rounded-lg border border-white/[0.1] bg-[#242424] px-3 py-1.5 text-[12.5px] text-[#DCDCE0] hover:bg-[#2E2E2E] cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={() => {
                const action = pendingLeave;
                setPendingLeave(null);
                handleDiscardDraft();
                if (action?.type === "page") setPage(action.target);
                else if (action?.type === "exit") invoke("exit_app").catch(() => {});
              }}
              className="rounded-lg border border-[#F87171]/30 bg-[#F87171]/[0.12] px-3 py-1.5 text-[12.5px] font-medium text-[#FCA5A5] hover:bg-[#F87171]/[0.2] cursor-pointer"
            >
              放弃修改
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={async () => {
                const action = pendingLeave;
                const ok = await handleSaveDraft();
                if (ok) {
                  setPendingLeave(null);
                  if (action?.type === "page") setPage(action.target);
                  else if (action?.type === "exit") invoke("exit_app").catch(() => {});
                }
              }}
              className="rounded-lg bg-[#F4F4F5] px-4 py-1.5 text-[12.5px] font-semibold text-[#111111] hover:bg-white cursor-pointer"
            >
              {pendingLeave?.type === "exit" ? "保存并退出" : "保存并继续"}
            </button>
          </>
        }
      />

      {/* Reload From Disk Confirmation Modal */}
      <Modal
        open={reloadConfirmOpen}
        title="从磁盘重新读取配置"
        description="当前有未保存的草稿修改，重新读取将会覆盖这些改动。确定继续？"
        onClose={() => setReloadConfirmOpen(false)}
        footer={
          <>
            <button
              type="button"
              onClick={() => setReloadConfirmOpen(false)}
              className="rounded-lg border border-white/[0.1] bg-[#242424] px-3.5 py-1.5 text-[12.5px] text-[#DCDCE0] hover:bg-[#2E2E2E] cursor-pointer"
            >
              取消
            </button>
            <button
              type="button"
              onClick={executeReloadFromDisk}
              className="rounded-lg bg-[#F4F4F5] px-4 py-1.5 text-[12.5px] font-medium text-[#111111] hover:bg-white cursor-pointer"
            >
              确认重新读取
            </button>
          </>
        }
      />
    </div>
  );
}
export default App;
