import { useState } from 'react';
import { ArrowLeft, Shield } from 'lucide-react';
import { AppRoute, WorkspaceConfig } from '../types';

interface AuthViewsProps {
  mode: 'signin' | 'signup' | 'forgot' | 'onboarding';
  workspace: WorkspaceConfig;
  onUpdateWorkspace: (patch: Partial<WorkspaceConfig>) => void;
  onNavigate: (route: AppRoute) => void;
  onSignInComplete: (email: string) => void;
}

export function AuthViews({ mode, workspace, onUpdateWorkspace, onNavigate, onSignInComplete }: AuthViewsProps) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [wsName, setWsName] = useState(workspace.name);
  const [wsSlug, setWsSlug] = useState(workspace.slug);
  const [language, setLanguage] = useState<'en' | 'ta'>('ta');
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setFeedback(null);

    if (mode === 'forgot') {
      if (!email.includes('@')) {
        setError('Enter a valid email address.');
        return;
      }
      setFeedback('Password reset instructions will be dispatched by the connected Django API server.');
      return;
    }

    if (mode === 'onboarding') {
      if (!wsName.trim() || !wsSlug.trim()) {
        setError('Workspace name and storefront slug are required.');
        return;
      }
      onUpdateWorkspace({
        name: wsName.trim(),
        slug: wsSlug.trim().toLowerCase().replace(/[^a-z0-9-]+/g, '-'),
        brandKit: {
          ...workspace.brandKit,
          storeName: wsName.trim(),
          slug: wsSlug.trim().toLowerCase().replace(/[^a-z0-9-]+/g, '-'),
        },
        globalPause: true,
        automationEnabled: false,
        dryRun: true,
      });
      onNavigate('dashboard');
      return;
    }

    if (!email.includes('@') || password.length < 8) {
      setError('Enter a valid email and a password of at least 8 characters.');
      return;
    }

    onSignInComplete(email);
    if (mode === 'signup') {
      onNavigate('onboarding');
    } else {
      onNavigate('dashboard');
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#060D1A] flex flex-col justify-center items-center px-6 py-12">
      <div className="w-full max-w-md">
        <button
          onClick={() => onNavigate('landing')}
          className="inline-flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200 mb-6"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          Back to AffiliatePilot AI
        </button>

        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-2xl p-8">
          <div className="mb-6">
            <h1 className="text-xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
              {mode === 'signin' && 'Sign in to workspace'}
              {mode === 'signup' && 'Create your workspace'}
              {mode === 'forgot' && 'Reset password'}
              {mode === 'onboarding' && 'Workspace onboarding'}
            </h1>
            <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">
              {mode === 'onboarding'
                ? 'New workspaces always start in Safe Preview Mode with live publishing paused.'
                : 'Uses in-memory JWT sessions when connected to your Django API backend.'}
            </p>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === 'signup' && (
              <div>
                <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Full name</label>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Priya Krishnan"
                  className="w-full px-3.5 py-2.5 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-500"
                />
              </div>
            )}

            {mode !== 'onboarding' && (
              <div>
                <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Email address</label>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@domain.com"
                  className="w-full px-3.5 py-2.5 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-500"
                />
              </div>
            )}

            {(mode === 'signin' || mode === 'signup') && (
              <div>
                <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Password</label>
                <input
                  type="password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Minimum 8 characters"
                  className="w-full px-3.5 py-2.5 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-500"
                />
              </div>
            )}

            {mode === 'onboarding' && (
              <>
                <div>
                  <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Workspace / store name</label>
                  <input
                    type="text"
                    value={wsName}
                    onChange={(e) => setWsName(e.target.value)}
                    className="w-full px-3.5 py-2.5 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Public storefront slug</label>
                  <input
                    type="text"
                    value={wsSlug}
                    onChange={(e) => setWsSlug(e.target.value)}
                    className="w-full px-3.5 py-2.5 text-sm font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Primary content language</label>
                  <div className="grid grid-cols-2 gap-2">
                    {(['ta', 'en'] as const).map((lang) => (
                      <button
                        type="button"
                        key={lang}
                        onClick={() => setLanguage(lang)}
                        className={`py-2 px-3 text-sm rounded-lg border transition-colors ${
                          language === lang
                            ? 'bg-emerald-600 text-white border-emerald-600'
                            : 'border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300'
                        }`}
                      >
                        {lang === 'ta' ? 'Tamil + English' : 'English Primary'}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-500/20 text-xs text-amber-700 dark:text-amber-300 flex gap-2">
                  <Shield className="w-4 h-4 shrink-0 mt-0.5" />
                  <span>DRY_RUN=true and global pause remain enabled until you verify integrations and explicitly authorize live publishing.</span>
                </div>
              </>
            )}

            {error && <p className="text-xs text-rose-500">{error}</p>}
            {feedback && <p className="text-xs text-emerald-600 dark:text-emerald-400">{feedback}</p>}

            <button
              type="submit"
              className="w-full py-2.5 px-4 text-sm font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white transition-colors"
            >
              {mode === 'signin' && 'Sign In'}
              {mode === 'signup' && 'Continue to Onboarding'}
              {mode === 'forgot' && 'Send Reset Link'}
              {mode === 'onboarding' && 'Enter Safe Workspace'}
            </button>
          </form>

          {mode !== 'onboarding' && (
            <div className="mt-6 pt-5 border-t border-slate-200 dark:border-slate-800/80 flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
              {mode === 'signin' ? (
                <>
                  <button onClick={() => onNavigate('forgot')} className="hover:text-emerald-500">Forgot password?</button>
                  <button onClick={() => onNavigate('signup')} className="hover:text-emerald-500">Create account</button>
                </>
              ) : (
                <button onClick={() => onNavigate('signin')} className="hover:text-emerald-500">Already have an account? Sign in</button>
              )}
              <button onClick={() => onNavigate('dashboard')} className="text-blue-600 dark:text-blue-400 hover:underline">
                Explore Preview
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
