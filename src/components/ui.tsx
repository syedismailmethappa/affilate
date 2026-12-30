import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  ImageOff,
  Info,
  X,
  AlertTriangle,
} from 'lucide-react';

export function StatusPill({
  tone,
  children,
}: {
  tone: 'emerald' | 'amber' | 'rose' | 'blue' | 'purple' | 'slate';
  children: React.ReactNode;
}) {
  const styles = {
    emerald: 'text-emerald-700 dark:text-emerald-400',
    amber: 'text-amber-700 dark:text-amber-400',
    rose: 'text-rose-700 dark:text-rose-400',
    blue: 'text-blue-700 dark:text-blue-400',
    purple: 'text-violet-700 dark:text-violet-400',
    slate: 'text-slate-600 dark:text-slate-400',
  }[tone];

  return (
    <span className={`inline-flex items-center text-[11px] font-medium whitespace-nowrap ${styles}`}>
      {children}
    </span>
  );
}

export function SafeImage({
  src,
  alt,
  className = '',
  fallbackLabel = 'No Authorized Image',
}: {
  src: string | null | undefined;
  alt: string;
  className?: string;
  fallbackLabel?: string;
}) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (!src || failed) {
    return (
      <div
        className={`flex flex-col items-center justify-center gap-1.5 bg-slate-100 dark:bg-[#091224] text-slate-400 dark:text-slate-500 text-center p-3 ${className}`}
        aria-label={alt}
      >
        <ImageOff className="w-5 h-5 opacity-70" />
        <span className="text-[11px] font-medium leading-tight">{fallbackLabel}</span>
      </div>
    );
  }

  return (
    <img
      src={src}
      alt={alt}
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className={className}
    />
  );
}

export function StatCard({
  label,
  value,
  sub,
  icon,
  trend,
  tone = 'emerald',
}: {
  label: string;
  value: string | number;
  sub?: string;
  icon?: React.ReactNode;
  trend?: string;
  tone?: 'emerald' | 'blue' | 'violet' | 'amber' | 'rose' | 'slate';
}) {
  const iconTone = {
    emerald: 'text-emerald-600 dark:text-emerald-400',
    blue: 'text-blue-600 dark:text-blue-400',
    violet: 'text-violet-600 dark:text-violet-400',
    amber: 'text-amber-600 dark:text-amber-400',
    rose: 'text-rose-600 dark:text-rose-400',
    slate: 'text-slate-500 dark:text-slate-400',
  }[tone];

  return (
    <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 flex flex-col justify-between gap-2.5 transition-colors hover:border-slate-300 dark:hover:border-slate-700/80">
      <div className="flex items-start justify-between gap-2">
        <span className="text-xs font-medium text-slate-500 dark:text-slate-400 leading-snug">
          {label}
        </span>
        {icon && <span className={`shrink-0 ${iconTone}`}>{icon}</span>}
      </div>
      <div className="flex items-baseline justify-between gap-2">
        <div className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-50 tabular-nums">
          {value}
        </div>
        {trend && (
          <span className="text-[11px] font-medium text-emerald-600 dark:text-emerald-400 tabular-nums whitespace-nowrap">
            {trend}
          </span>
        )}
      </div>
      {sub && (
        <span className="text-[11px] text-slate-500 dark:text-slate-400 leading-snug">
          {sub}
        </span>
      )}
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 pb-5 border-b border-slate-200/90 dark:border-slate-800/80">
      <div className="min-w-0">
        <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-50">
          {title}
        </h1>
        <p className="text-sm text-slate-600 dark:text-slate-400 mt-1 max-w-2xl leading-relaxed">
          {subtitle}
        </p>
      </div>
      {action && <div className="flex items-center gap-2 shrink-0 flex-wrap">{action}</div>}
    </div>
  );
}

export function ProgressBar({
  value,
  max = 100,
  tone = 'emerald',
  heightClass = 'h-1.5',
}: {
  value: number;
  max?: number;
  tone?: 'emerald' | 'blue' | 'violet' | 'amber' | 'rose';
  heightClass?: string;
}) {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
  const fill = {
    emerald: 'bg-emerald-500',
    blue: 'bg-blue-500',
    violet: 'bg-violet-500',
    amber: 'bg-amber-500',
    rose: 'bg-rose-500',
  }[tone];

  return (
    <div
      className={`w-full rounded-full bg-slate-200/80 dark:bg-slate-800/90 overflow-hidden ${heightClass}`}
      role="progressbar"
      aria-valuenow={Math.round(pct)}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div
        className={`h-full rounded-full transition-all duration-300 ${fill}`}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

export function ReadinessMeter({
  score,
  compact = false,
}: {
  score: number;
  compact?: boolean;
}) {
  const tone = score >= 85 ? 'emerald' : score >= 55 ? 'amber' : 'rose';
  const textTone =
    tone === 'emerald'
      ? 'text-emerald-600 dark:text-emerald-400'
      : tone === 'amber'
        ? 'text-amber-600 dark:text-amber-400'
        : 'text-rose-600 dark:text-rose-400';

  return (
    <div className={compact ? 'flex items-center gap-2 min-w-[96px]' : 'space-y-1'}>
      {!compact && (
        <div className="flex items-center justify-between text-[11px]">
          <span className="text-slate-500 dark:text-slate-400">Readiness</span>
          <span className={`font-semibold tabular-nums ${textTone}`}>{score}%</span>
        </div>
      )}
      <ProgressBar value={score} max={100} tone={tone} heightClass={compact ? 'h-1.5 w-14' : 'h-1.5'} />
      {compact && (
        <span className={`text-[11px] font-semibold tabular-nums ${textTone}`}>{score}%</span>
      )}
    </div>
  );
}

export function SkeletonCard() {
  return (
    <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
      <div className="skeleton-bar h-3.5 w-24 rounded" />
      <div className="skeleton-bar h-7 w-20 rounded" />
      <div className="skeleton-bar h-3 w-36 rounded" />
    </div>
  );
}

export function SkeletonTableRows({ rows = 5, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, rIdx) => (
        <tr key={rIdx} className="border-b border-slate-100 dark:border-slate-800/60">
          {Array.from({ length: cols }).map((__, cIdx) => (
            <td key={cIdx} className="px-4 py-3.5">
              <div
                className={`skeleton-bar h-3.5 rounded ${
                  cIdx === 0 ? 'w-40' : cIdx === cols - 1 ? 'w-16 ml-auto' : 'w-20'
                }`}
              />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl py-12 px-6 text-center flex flex-col items-center justify-center gap-3">
      {icon && (
        <div className="w-10 h-10 rounded-xl bg-slate-100 dark:bg-slate-800/70 text-slate-500 dark:text-slate-400 flex items-center justify-center">
          {icon}
        </div>
      )}
      <div className="space-y-1 max-w-md">
        <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{title}</h3>
        <p className="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">{description}</p>
      </div>
      {action && <div className="pt-1">{action}</div>}
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3 px-4 py-3 rounded-xl border border-rose-500/30 bg-rose-500/10 text-xs text-rose-700 dark:text-rose-300">
      <div className="flex items-center gap-2 min-w-0">
        <AlertCircle className="w-4 h-4 shrink-0" />
        <span className="truncate">{message}</span>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="px-2.5 py-1 rounded-md border border-rose-500/40 font-semibold hover:bg-rose-500/10 shrink-0 whitespace-nowrap"
        >
          Retry
        </button>
      )}
    </div>
  );
}

export function Drawer({
  open,
  onClose,
  title,
  subtitle,
  widthClass = 'max-w-xl',
  children,
  footer,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  widthClass?: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 bg-slate-950/55 backdrop-blur-[2px] flex justify-end"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div
        className={`animate-drawer-in w-full ${widthClass} bg-white dark:bg-[#0C1527] border-l border-slate-200 dark:border-slate-800 h-full flex flex-col`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800 flex items-start justify-between gap-4 shrink-0">
          <div className="min-w-0">
            <h2 className="text-base font-bold text-slate-900 dark:text-slate-50 truncate">
              {title}
            </h2>
            {subtitle && (
              <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5 truncate">
                {subtitle}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close panel"
            className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-slate-900 dark:hover:text-slate-100 shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
        {footer && (
          <div className="px-6 py-3.5 border-t border-slate-200 dark:border-slate-800 shrink-0 bg-slate-50/70 dark:bg-[#091224]">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

export interface ToastItem {
  id: string;
  tone: 'success' | 'error' | 'warning' | 'info';
  title: string;
  message?: string;
}

export function ToastStack({
  toasts,
  onDismiss,
}: {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
}) {
  if (toasts.length === 0) return null;

  return (
    <div
      className="fixed bottom-20 lg:bottom-5 right-5 z-[60] flex flex-col gap-2 max-w-sm w-full pointer-events-none"
      aria-live="polite"
    >
      {toasts.map((t) => {
        const meta = {
          success: {
            border: 'border-emerald-500/35',
            icon: <CheckCircle2 className="w-4 h-4 text-emerald-500 shrink-0 mt-0.5" />,
          },
          error: {
            border: 'border-rose-500/35',
            icon: <AlertCircle className="w-4 h-4 text-rose-500 shrink-0 mt-0.5" />,
          },
          warning: {
            border: 'border-amber-500/35',
            icon: <AlertTriangle className="w-4 h-4 text-amber-500 shrink-0 mt-0.5" />,
          },
          info: {
            border: 'border-blue-500/35',
            icon: <Info className="w-4 h-4 text-blue-500 shrink-0 mt-0.5" />,
          },
        }[t.tone];

        return (
          <div
            key={t.id}
            className={`pointer-events-auto animate-page-enter bg-white dark:bg-[#0C1527] border ${meta.border} rounded-xl px-4 py-3 flex items-start gap-2.5 text-xs shadow-sm`}
          >
            {meta.icon}
            <div className="flex-1 min-w-0">
              <p className="font-semibold text-slate-900 dark:text-slate-100">{t.title}</p>
              {t.message && (
                <p className="text-slate-600 dark:text-slate-400 mt-0.5 leading-snug">
                  {t.message}
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => onDismiss(t.id)}
              aria-label="Dismiss notification"
              className="text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 p-0.5 shrink-0"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
