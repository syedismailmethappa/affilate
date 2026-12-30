import { useState } from 'react';
import { Package } from 'lucide-react';

interface SafeImageProps {
  src?: string;
  alt: string;
  className?: string;
  fallbackLabel?: string;
}

export function SafeImage({ src, alt, className = 'w-full h-44 object-cover', fallbackLabel }: SafeImageProps) {
  const [failed, setFailed] = useState(false);

  if (!src || failed) {
    return (
      <div
        className={`flex flex-col items-center justify-center gap-2 bg-gradient-to-br from-slate-200 to-slate-100 dark:from-[#101C32] dark:to-[#0A1324] text-slate-500 dark:text-slate-400 ${className}`}
        role="img"
        aria-label={alt}
      >
        <Package className="w-6 h-6 opacity-60" />
        <span className="text-xs text-center px-4 truncate max-w-full">{fallbackLabel || alt}</span>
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

interface StatCardProps {
  label: string;
  value: string | number;
  subtext?: string;
  tone?: 'default' | 'emerald' | 'blue' | 'amber' | 'purple' | 'rose';
}

const TONE_VALUE_CLASSES = {
  default: 'text-slate-900 dark:text-slate-100',
  emerald: 'text-emerald-600 dark:text-emerald-400',
  blue: 'text-blue-600 dark:text-blue-400',
  amber: 'text-amber-600 dark:text-amber-400',
  purple: 'text-purple-600 dark:text-purple-400',
  rose: 'text-rose-600 dark:text-rose-400',
};

export function StatCard({ label, value, subtext, tone = 'default' }: StatCardProps) {
  return (
    <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 flex flex-col gap-1.5">
      <span className="text-xs font-medium text-slate-500 dark:text-slate-400">{label}</span>
      <span className={`text-2xl font-semibold tracking-tight tabular-nums font-mono ${TONE_VALUE_CLASSES[tone]}`}>
        {value}
      </span>
      {subtext && <span className="text-xs text-slate-500 dark:text-slate-400">{subtext}</span>}
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 pb-6 border-b border-slate-200 dark:border-slate-800/80">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">{title}</h1>
        {subtitle && <p className="text-sm text-slate-600 dark:text-slate-400 mt-1">{subtitle}</p>}
      </div>
      {action && <div className="flex items-center gap-3 shrink-0">{action}</div>}
    </div>
  );
}
