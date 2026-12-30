import { Pause, Play, RotateCcw, Shield, XCircle } from 'lucide-react';
import { AutomationJob, PublishingSlot, WorkspaceConfig } from '../types';
import { PageHeader } from './ui';

interface CalendarProps {
  slots: PublishingSlot[];
  onToggleSlot: (id: string) => void;
}

export function ContentCalendarView({ slots, onToggleSlot }: CalendarProps) {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Content Calendar"
        subtitle="Editable Asia/Kolkata schedule. Each post prepares 35 minutes early to recheck stock, price, and rights."
      />
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800/80">
              <tr>
                <th className="text-left font-medium px-6 py-3">Time (IST)</th>
                <th className="text-left font-medium px-4 py-3">Slot label</th>
                <th className="text-left font-medium px-4 py-3">Type</th>
                <th className="text-left font-medium px-4 py-3">Language</th>
                <th className="text-left font-medium px-4 py-3">Prep lead</th>
                <th className="text-right font-medium px-6 py-3">Active</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800/60">
              {slots.map((slot) => (
                <tr key={slot.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/30">
                  <td className="px-6 py-3.5 font-mono tabular-nums text-emerald-600 dark:text-emerald-400">{slot.timeIst}</td>
                  <td className="px-4 py-3.5 font-medium">{slot.label}</td>
                  <td className="px-4 py-3.5 text-xs capitalize text-slate-500 dark:text-slate-400">{slot.contentKind}</td>
                  <td className="px-4 py-3.5 text-xs uppercase text-slate-500 dark:text-slate-400">{slot.language}</td>
                  <td className="px-4 py-3.5 text-xs font-mono tabular-nums text-slate-500">{slot.prepLeadMinutes}m</td>
                  <td className="px-6 py-3.5 text-right">
                    <button
                      onClick={() => onToggleSlot(slot.id)}
                      className={`px-3 py-1 text-xs font-medium rounded-md ${
                        slot.active ? 'bg-emerald-600/15 text-emerald-600 dark:text-emerald-400' : 'bg-slate-200 dark:bg-slate-800 text-slate-500'
                      }`}
                    >
                      {slot.active ? 'Enabled' : 'Paused'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

interface AutomationCenterProps {
  workspace: WorkspaceConfig;
  onUpdateWorkspace: (patch: Partial<WorkspaceConfig>) => void;
}

export function AutomationCenterView({ workspace, onUpdateWorkspace }: AutomationCenterProps) {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Automation Center"
        subtitle="Global pause, daily quotas, media-rights enforcement, and server publishing safeguards."
        action={
          <button
            onClick={() => onUpdateWorkspace({ globalPause: !workspace.globalPause })}
            className={`inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg text-white ${
              workspace.globalPause ? 'bg-emerald-600 hover:bg-emerald-500' : 'bg-amber-600 hover:bg-amber-500'
            }`}
          >
            {workspace.globalPause ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
            {workspace.globalPause ? 'Resume Workspace Queue' : 'Pause All Automation'}
          </button>
        }
      />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-5">
          <h2 className="text-base font-semibold">Daily limits & preparation</h2>
          <div className="grid grid-cols-3 gap-4">
            <div>
              <label className="block text-xs text-slate-500 mb-1">Max images / day</label>
              <input
                type="number"
                min={0}
                max={20}
                value={workspace.maxImagesPerDay}
                onChange={(e) => onUpdateWorkspace({ maxImagesPerDay: Number(e.target.value) })}
                className="w-full px-3 py-2 text-sm font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Max Reels / day</label>
              <input
                type="number"
                min={0}
                max={10}
                value={workspace.maxReelsPerDay}
                onChange={(e) => onUpdateWorkspace({ maxReelsPerDay: Number(e.target.value) })}
                className="w-full px-3 py-2 text-sm font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Prep lead (min)</label>
              <input
                type="number"
                min={10}
                max={120}
                value={workspace.prepLeadMinutes}
                onChange={(e) => onUpdateWorkspace({ prepLeadMinutes: Number(e.target.value) })}
                className="w-full px-3 py-2 text-sm font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
          </div>

          <label className="flex items-center justify-between gap-4 pt-3 border-t border-slate-200 dark:border-slate-800/80 text-sm cursor-pointer">
            <span>Block image/Reel render if media rights are unverified</span>
            <input
              type="checkbox"
              checked={workspace.blockRenderWithoutRights}
              onChange={(e) => onUpdateWorkspace({ blockRenderWithoutRights: e.target.checked })}
              className="w-4 h-4 accent-emerald-600"
            />
          </label>
        </div>

        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
          <div className="flex items-center gap-2">
            <Shield className="w-4 h-4 text-emerald-500" />
            <h2 className="text-base font-semibold">Publishing safeguard gates</h2>
          </div>
          <div className="divide-y divide-slate-200 dark:divide-slate-800/60 text-sm">
            {[
              ['DRY_RUN', String(workspace.dryRun)],
              ['ALLOW_LIVE_PUBLISHING', String(workspace.allowLivePublishing)],
              ['ENABLE_SCHEDULED_LIVE_PUBLISHING', String(workspace.scheduledLivePublishing)],
              ['AUTOMATION_ENABLED', String(workspace.automationEnabled)],
              ['WORKSPACE_GLOBAL_PAUSE', String(workspace.globalPause)],
            ].map(([env, val]) => (
              <div key={env} className="py-2.5 flex items-center justify-between">
                <code className="text-xs font-mono text-slate-600 dark:text-slate-300">{env}</code>
                <span className="text-xs font-mono font-semibold text-amber-600 dark:text-amber-400">{val}</span>
              </div>
            ))}
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Production live gates are enforced on the Django backend via environment variables and cannot be bypassed from the browser.
          </p>
        </div>
      </div>
    </div>
  );
}

interface QueueProps {
  jobs: AutomationJob[];
  onRetryJob: (id: string) => void;
  onCancelJob: (id: string) => void;
  onReconcileJob: (id: string) => void;
}

export function PublishingQueueView({ jobs, onRetryJob, onCancelJob, onReconcileJob }: QueueProps) {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Publishing Queue"
        subtitle="Persistent database job queue with idempotency keys, lease heartbeats, and reconciliation protection for uncertain publishes."
      />
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800/80">
              <tr>
                <th className="text-left font-medium px-6 py-3">Job type</th>
                <th className="text-left font-medium px-4 py-3">Status</th>
                <th className="text-left font-medium px-4 py-3">Scheduled (IST)</th>
                <th className="text-left font-medium px-4 py-3">Attempts</th>
                <th className="text-left font-medium px-4 py-3">Idempotency key</th>
                <th className="text-right font-medium px-6 py-3">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800/60">
              {jobs.map((job) => (
                <tr key={job.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/30">
                  <td className="px-6 py-3.5 font-medium">{job.jobType.replace(/_/g, ' ')}</td>
                  <td className="px-4 py-3.5 text-xs capitalize">
                    <span className={job.requiresReconciliation ? 'text-amber-600 dark:text-amber-400 font-medium' : 'text-slate-600 dark:text-slate-300'}>
                      {job.status.replace('_', ' ')}
                    </span>
                  </td>
                  <td className="px-4 py-3.5 font-mono text-xs tabular-nums text-slate-500">{job.scheduledFor}</td>
                  <td className="px-4 py-3.5 font-mono text-xs tabular-nums text-slate-500">
                    {job.attemptCount}/{job.maxRetries}
                  </td>
                  <td className="px-4 py-3.5 font-mono text-[11px] text-slate-500 max-w-[210px] truncate">{job.idempotencyKey}</td>
                  <td className="px-6 py-3.5 text-right space-x-2 whitespace-nowrap">
                    {job.requiresReconciliation ? (
                      <button
                        onClick={() => onReconcileJob(job.id)}
                        className="px-2.5 py-1 text-xs font-medium rounded-md bg-amber-600 text-white hover:bg-amber-500"
                      >
                        Mark Reconciled
                      </button>
                    ) : job.status === 'failed' || job.status === 'queued' ? (
                      <button onClick={() => onRetryJob(job.id)} className="inline-flex items-center gap-1 text-xs text-blue-600 dark:text-blue-400 hover:underline">
                        <RotateCcw className="w-3 h-3" />
                        Retry
                      </button>
                    ) : null}
                    {job.status !== 'completed' && job.status !== 'cancelled' && (
                      <button onClick={() => onCancelJob(job.id)} className="inline-flex items-center gap-1 text-xs text-rose-500 hover:underline">
                        <XCircle className="w-3 h-3" />
                        Cancel
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
