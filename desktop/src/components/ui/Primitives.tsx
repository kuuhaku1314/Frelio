import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, X } from "lucide-react";
import type { BadgeTone } from "../../lib/bridge";

const BADGE_CLASSES: Record<BadgeTone, string> = {
  neutral: "bg-white/[0.06] text-[#A8A8B0] border-white/[0.09]",
  blue: "bg-[#56B4FF]/[0.11] text-[#6EC2FF] border-[#56B4FF]/[0.24]",
  emerald: "bg-[#34D399]/[0.11] text-[#4ADE80] border-[#34D399]/[0.24]",
  amber: "bg-[#F59E0B]/[0.11] text-[#FBBF24] border-[#F59E0B]/[0.26]",
  violet: "bg-[#A78BFA]/[0.12] text-[#C4B5FD] border-[#A78BFA]/[0.25]",
  rose: "bg-[#F87171]/[0.12] text-[#FCA5A5] border-[#F87171]/[0.26]",
};

export function Badge({
  children,
  tone = "neutral",
  mono = false,
  className = "",
}: {
  children: React.ReactNode;
  tone?: BadgeTone;
  mono?: boolean;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium leading-4 whitespace-nowrap ${
        BADGE_CLASSES[tone]
      } ${mono ? "font-mono-num" : ""} ${className}`}
    >
      {children}
    </span>
  );
}

export function Switch({
  checked,
  onChange,
  label,
  disabled = false,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label?: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={(e) => {
        e.stopPropagation();
        if (!disabled) onChange(!checked);
      }}
      className={`group inline-flex items-center gap-2 focus:outline-none ${
        disabled ? "opacity-45 cursor-not-allowed" : "cursor-pointer"
      }`}
    >
      {label && (
        <span className={`text-[12px] transition-colors ${checked ? "text-[#DCDCE0]" : "text-[#7A7A82]"}`}>
          {label}
        </span>
      )}
      <span
        className={`relative inline-flex h-[20px] w-[36px] shrink-0 items-center rounded-full border transition-all duration-150 ${
          checked
            ? "bg-[#56B4FF] border-[#56B4FF]"
            : "bg-[#151515] border-white/[0.16] group-hover:border-white/[0.26]"
        }`}
      >
        <span
          className={`inline-block h-[14px] w-[14px] rounded-full shadow-sm transition-transform duration-150 ${
            checked ? "translate-x-[18px] bg-[#0B1218]" : "translate-x-[2px] bg-[#A2A2AA]"
          }`}
        />
      </span>
    </button>
  );
}

export interface SelectOption {
  value: string;
  label: string;
  description?: string;
  disabled?: boolean;
}

export function Select({
  value,
  options,
  onChange,
  placeholder = "请选择",
  className = "",
  align = "left",
}: {
  value: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  placeholder?: string;
  className?: string;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<React.CSSProperties | null>(null);
  const current = options.find((o) => o.value === value);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const updatePos = () => {
      const rect = triggerRef.current?.getBoundingClientRect();
      if (!rect) return;
      const spaceBelow = window.innerHeight - rect.bottom - 12;
      const openUp = spaceBelow < 220 && rect.top > spaceBelow;
      const style: React.CSSProperties = {
        position: "fixed",
        minWidth: Math.max(200, rect.width),
        maxWidth: Math.min(360, window.innerWidth - 16),
        zIndex: 100,
      };
      if (openUp) {
        style.bottom = window.innerHeight - rect.top + 6;
      } else {
        style.top = rect.bottom + 6;
      }
      if (align === "right") {
        style.right = Math.max(8, window.innerWidth - rect.right);
      } else {
        style.left = Math.max(8, Math.min(rect.left, window.innerWidth - Math.max(200, rect.width) - 8));
      }
      setPos(style);
    };
    updatePos();
    const onDocClick = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        triggerRef.current &&
        !triggerRef.current.contains(target) &&
        (!menuRef.current || !menuRef.current.contains(target))
      ) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    const onScroll = (e: Event) => {
      if (menuRef.current && menuRef.current.contains(e.target as Node)) return;
      setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", updatePos);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", updatePos);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, align]);

  return (
    <div className={`relative inline-block ${className}`}>
      <button
        ref={triggerRef}
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((v) => !v);
        }}
        className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-1.5 text-[12.5px] transition-colors cursor-pointer ${
          open
            ? "border-white/[0.24] bg-[#282828] text-[#F4F4F5]"
            : "border-white/[0.1] bg-[#232323] text-[#E6E6E8] hover:border-white/[0.18] hover:bg-[#282828]"
        }`}
      >
        <span className="truncate">{current ? current.label : placeholder}</span>
        <ChevronDown
          size={14}
          className={`shrink-0 text-[#86868E] transition-transform duration-150 ${open ? "rotate-180" : ""}`}
        />
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={menuRef}
            style={pos}
            className="animate-pop-in max-h-64 overflow-y-auto rounded-xl border border-white/[0.12] bg-[#1D1D1D] p-1 shadow-[0_14px_38px_rgba(0,0,0,0.68)]"
          >
            {options.map((opt) => {
              const active = opt.value === value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  disabled={opt.disabled}
                  onClick={(e) => {
                    e.stopPropagation();
                    if (!opt.disabled) {
                      onChange(opt.value);
                      setOpen(false);
                    }
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12.5px] transition-colors ${
                    opt.disabled
                      ? "opacity-40 cursor-not-allowed text-[#787880]"
                      : active
                      ? "bg-white/[0.09] text-white font-medium cursor-pointer"
                      : "text-[#D4D4D8] hover:bg-white/[0.06] cursor-pointer"
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="truncate">{opt.label}</div>
                    {opt.description && (
                      <div className="truncate text-[11px] text-[#7A7A82]">{opt.description}</div>
                    )}
                  </div>
                  {active && <Check size={13} className="shrink-0 text-[#56B4FF]" />}
                </button>
              );
            })}
          </div>,
          document.body
        )}
    </div>
  );
}

export interface MenuItemSpec {
  label?: string;
  hint?: string;
  danger?: boolean;
  disabled?: boolean;
  divider?: boolean;
  section?: string;
  icon?: React.ReactNode;
  onClick?: () => void;
}

export function PopoverMenu({
  trigger,
  items,
  align = "right",
  minWidth = 210,
}: {
  trigger: (open: boolean) => React.ReactNode;
  items: MenuItemSpec[];
  align?: "left" | "right";
  minWidth?: number;
}) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<React.CSSProperties | null>(null);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const updatePos = () => {
      const rect = triggerRef.current?.getBoundingClientRect();
      if (!rect) return;
      const spaceBelow = window.innerHeight - rect.bottom - 12;
      const openUp = spaceBelow < 240 && rect.top > spaceBelow;
      const style: React.CSSProperties = {
        position: "fixed",
        minWidth,
        maxWidth: Math.min(340, window.innerWidth - 16),
        zIndex: 100,
      };
      if (openUp) {
        style.bottom = window.innerHeight - rect.top + 6;
      } else {
        style.top = rect.bottom + 6;
      }
      if (align === "right") {
        style.right = Math.max(8, window.innerWidth - rect.right);
      } else {
        style.left = Math.max(8, Math.min(rect.left, window.innerWidth - minWidth - 8));
      }
      setPos(style);
    };
    updatePos();
    const onDocClick = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        triggerRef.current &&
        !triggerRef.current.contains(target) &&
        (!menuRef.current || !menuRef.current.contains(target))
      ) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    const onScroll = (e: Event) => {
      if (menuRef.current && menuRef.current.contains(e.target as Node)) return;
      setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", updatePos);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", updatePos);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, align, minWidth]);

  return (
    <div ref={triggerRef} className="relative inline-flex">
      <div
        onClick={(e) => {
          e.stopPropagation();
          setOpen((v) => !v);
        }}
      >
        {trigger(open)}
      </div>
      {open &&
        pos &&
        createPortal(
          <div
            ref={menuRef}
            style={pos}
            className="animate-pop-in max-h-[380px] overflow-y-auto rounded-xl border border-white/[0.12] bg-[#1D1D1D] p-1 shadow-[0_16px_42px_rgba(0,0,0,0.72)]"
          >
            {items.map((item, idx) => {
              if (item.divider) {
                return <div key={`d-${idx}`} className="my-1 h-px bg-white/[0.07]" />;
              }
              if (item.section) {
                return (
                  <div
                    key={`s-${idx}`}
                    className="px-2.5 pb-1 pt-2 text-[10.5px] font-semibold tracking-wider text-[#6E6E76] uppercase"
                  >
                    {item.section}
                  </div>
                );
              }
              return (
                <button
                  key={`i-${idx}`}
                  type="button"
                  disabled={item.disabled}
                  onClick={(e) => {
                    e.stopPropagation();
                    if (!item.disabled && item.onClick) {
                      setOpen(false);
                      item.onClick();
                    }
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12.5px] transition-colors ${
                    item.disabled
                      ? "opacity-40 cursor-not-allowed text-[#787880]"
                      : item.danger
                      ? "text-[#F87171] hover:bg-[#F87171]/[0.12] cursor-pointer"
                      : "text-[#DCDCE0] hover:bg-white/[0.07] hover:text-white cursor-pointer"
                  }`}
                >
                  <span className="flex items-center gap-2 truncate">
                    {item.icon && <span className="shrink-0 opacity-75">{item.icon}</span>}
                    <span className="truncate">{item.label}</span>
                  </span>
                  {item.hint && <span className="shrink-0 text-[11px] text-[#7A7A82]">{item.hint}</span>}
                </button>
              );
            })}
          </div>,
          document.body
        )}
    </div>
  );
}

export function Modal({
  open,
  title,
  description,
  onClose,
  children,
  footer,
}: {
  open: boolean;
  title: string;
  description?: string;
  onClose: () => void;
  children?: React.ReactNode;
  footer?: React.ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-[2px] p-4"
      onClick={onClose}
    >
      <div
        className="animate-pop-in w-full max-w-[420px] rounded-2xl border border-white/[0.11] bg-[#1C1C1C] p-5 shadow-[0_24px_64px_rgba(0,0,0,0.75)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-[15px] font-semibold text-[#F4F4F5]">{title}</h3>
            {description && (
              <p className="mt-1.5 text-[12.5px] leading-relaxed text-[#9898A0]">{description}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-[#787880] hover:bg-white/[0.07] hover:text-[#ECECEC] cursor-pointer"
          >
            <X size={15} />
          </button>
        </div>
        {children && <div className="mt-4">{children}</div>}
        {footer && <div className="mt-5 flex items-center justify-end gap-2">{footer}</div>}
      </div>
    </div>
  );
}

export function Accordion({ open, children }: { open: boolean; children: React.ReactNode }) {
  return (
    <div className="accordion-grid" data-open={open ? "true" : "false"}>
      <div className="accordion-inner">{children}</div>
    </div>
  );
}
