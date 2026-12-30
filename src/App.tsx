import { useEffect, useMemo, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  BarChart3,
  Bell,
  Calendar,
  ChevronLeft,
  Compass,
  Cpu,
  Globe,
  LayoutDashboard,
  Link2,
  ListChecks,
  Menu,
  Moon,
  Network,
  Package,
  Search,
  Settings,
  Sparkles,
  Sun,
  Tag,
  Video,
  X,
} from 'lucide-react';
import {
  AffiliateNetworkAccount,
  AppRoute,
  AutomationJob,
  CommissionRecord,
  ContentDraft,
  DjangoWorkspaceSummary,
  NotificationItem,
  Product,
  PublishingSlot,
  WorkspaceConfig,
} from './types';
import { setAccessToken } from './lib/api';
import {
  INITIAL_WORKSPACE,
  PREVIEW_COMMISSIONS,
  PREVIEW_DRAFTS,
  PREVIEW_JOBS,
  PREVIEW_NETWORKS,
  PREVIEW_NOTIFICATIONS,
  PREVIEW_PRODUCTS,
  PREVIEW_SLOTS,
} from './data/previewData';
import { LandingPage } from './components/LandingPage';
import { AuthViews } from './components/AuthViews';
import { StorefrontView } from './components/StorefrontView';
import { DashboardView } from './components/DashboardView';
import { AffiliateNetworksView, ProductCatalogView } from './components/CommerceViews';
import { ContentStudioView, MediaStudioView } from './components/ContentViews';
import {
  AutomationCenterView,
  ContentCalendarView,
  PublishingQueueView,
} from './components/AutomationViews';
import {
  AnalyticsView,
  IntegrationsView,
  NotificationsView,
  SettingsView,
} from './components/WorkspaceViews';

const queryClient = new QueryClient();

interface NavItem {
  route: AppRoute;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}

const NAV_GROUPS: Array<{ title: string; items: NavItem[] }> = [
  {
    title: 'Overview',
    items: [{ route: 'dashboard', label: 'Dashboard', icon: LayoutDashboard }],
  },
  {
    title: 'Commerce',
    items: [
      { route: 'discovery', label: 'Product Discovery', icon: Compass },
      { route: 'catalog', label: 'Product Catalog', icon: Package },
      { route: 'networks', label: 'Affiliate Networks', icon: Network },
      { route: 'deals', label: 'Deals & Offers', icon: Tag },
      { route: 'storefront', label: 'Public Storefront', icon: Globe },
    ],
  },
  {
    title: 'Content',
    items: [
      { route: 'content', label: 'Content Studio', icon: Sparkles },
      { route: 'media', label: 'Image & Reel Studio', icon: Video },
      { route: 'calendar', label: 'Content Calendar', icon: Calendar },
    ],
  },
  {
    title: 'Automation',
    items: [
      { route: 'automation', label: 'Automation Center', icon: Cpu },
      { route: 'queue', label: 'Publishing Queue', icon: ListChecks },
    ],
  },
  {
    title: 'Performance',
    items: [{ route: 'analytics', label: 'Analytics & Reports', icon: BarChart3 }],
  },
  {
    title: 'Workspace',
    items: [
      { route: 'integrations', label: 'Integrations', icon: Link2 },
      { route: 'notifications', label: 'Notifications', icon: Bell },
      { route: 'settings', label: 'Settings', icon: Settings },
    ],
  },
];

function AffiliatePilotShell() {
  const [route, setRoute] = useState<AppRoute>('landing');
  const [darkMode, setDarkMode] = useState(true);
  const [collapsed, setCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [globalQuery, setGlobalQuery] = useState('');
  const [signedInEmail, setSignedInEmail] = useState<string | null>(null);
  const [liveWorkspaces, setLiveWorkspaces] = useState<DjangoWorkspaceSummary[]>([]);
  const [liveWorkspaceId, setLiveWorkspaceId] = useState<string | null>(null);
  const [oauthNotice, setOauthNotice] = useState<{ status: string; message: string } | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const [workspace, setWorkspace] = useState<WorkspaceConfig>(INITIAL_WORKSPACE);
  const [products, setProducts] = useState<Product[]>(PREVIEW_PRODUCTS);
  const [networks, setNetworks] = useState<AffiliateNetworkAccount[]>(PREVIEW_NETWORKS);
  const [drafts, setDrafts] = useState<ContentDraft[]>(PREVIEW_DRAFTS);
  const [slots, setSlots] = useState<PublishingSlot[]>(PREVIEW_SLOTS);
  const [jobs, setJobs] = useState<AutomationJob[]>(PREVIEW_JOBS);
  const [commissions, setCommissions] = useState<CommissionRecord[]>(PREVIEW_COMMISSIONS);
  const [notifications, setNotifications] = useState<NotificationItem[]>(PREVIEW_NOTIFICATIONS);
  const [localClicks, setLocalClicks] = useState(0);

  const notify = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3200);
  };

  useEffect(() => {
    document.documentElement.classList.toggle('dark', darkMode);
  }, [darkMode]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const provider = params.get('oauth_provider');
    const oauthStatus = params.get('oauth_status');
    const oauthMsg = params.get('oauth_message') || '';
    if (provider && oauthStatus) {
      setOauthNotice({ status: oauthStatus, message: oauthMsg });
      setRoute('integrations');
      params.delete('oauth_provider');
      params.delete('oauth_status');
      params.delete('oauth_message');
      const nextSearch = params.toString();
      const nextUrl = `${window.location.pathname}${nextSearch ? `?${nextSearch}` : ''}${window.location.hash}`;
      window.history.replaceState({}, '', nextUrl);
    }
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setSearchOpen((prev) => !prev);
      }
      if (e.key === 'Escape') setSearchOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const unreadCount = notifications.filter((n) => !n.read).length;

  const searchResults = useMemo(() => {
    const q = globalQuery.trim().toLowerCase();
    const flatNav = NAV_GROUPS.flatMap((g) => g.items);
    if (!q) return { pages: flatNav.slice(0, 6), products: products.slice(0, 4) };
    return {
      pages: flatNav.filter((item) => item.label.toLowerCase().includes(q)),
      products: products.filter((p) => p.title.toLowerCase().includes(q) || p.merchant.toLowerCase().includes(q)),
    };
  }, [globalQuery, products]);

  const updateWorkspace = (patch: Partial<WorkspaceConfig>) => {
    setWorkspace((prev) => ({ ...prev, ...patch }));
  };

  const navigate = (next: AppRoute) => {
    setRoute(next);
    setMobileMenuOpen(false);
    setSearchOpen(false);
  };

  if (route === 'landing') {
    return <LandingPage onNavigate={navigate} />;
  }

  if (route === 'signin' || route === 'signup' || route === 'forgot' || route === 'onboarding') {
    return (
      <AuthViews
        mode={route}
        workspace={workspace}
        onUpdateWorkspace={updateWorkspace}
        onNavigate={navigate}
        onSignInComplete={(email) => setSignedInEmail(email)}
      />
    );
  }

  if (route === 'storefront') {
    return (
      <StorefrontView
        workspace={workspace}
        products={products}
        onBack={() => navigate(signedInEmail ? 'dashboard' : 'landing')}
        onOutboundClick={(product) => {
          setLocalClicks((c) => c + 1);
          notify(`Recorded local outbound interaction for ${product.title}.`);
        }}
      />
    );
  }

  const sidebarContent = (
    <div className="flex flex-col h-full">
      <div className="h-16 px-4 flex items-center justify-between border-b border-slate-200 dark:border-slate-800/80 shrink-0">
        {!collapsed && (
          <button
            onClick={() => navigate('landing')}
            className="text-base font-bold tracking-tight text-slate-900 dark:text-slate-100 truncate"
          >
            AffiliatePilot AI
          </button>
        )}
        <button
          onClick={() => setCollapsed((c) => !c)}
          className="hidden lg:inline-flex p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          <ChevronLeft className={`w-4 h-4 transition-transform ${collapsed ? 'rotate-180' : ''}`} />
        </button>
        <button
          onClick={() => setMobileMenuOpen(false)}
          className="lg:hidden p-1.5 rounded-lg text-slate-500"
          aria-label="Close navigation"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 py-4 space-y-5">
        {NAV_GROUPS.map((group) => (
          <div key={group.title} className="space-y-1">
            {!collapsed && (
              <p className="px-2.5 pb-1 text-[11px] font-medium text-slate-400 dark:text-slate-500">
                {group.title}
              </p>
            )}
            {group.items.map((item) => {
              const Icon = item.icon;
              const active = route === item.route;
              return (
                <button
                  key={item.route}
                  onClick={() => navigate(item.route)}
                  title={collapsed ? item.label : undefined}
                  className={`w-full flex items-center gap-3 px-2.5 py-2 rounded-lg text-sm transition-colors ${
                    active
                      ? 'bg-emerald-600/12 text-emerald-700 dark:text-emerald-400 font-medium'
                      : 'text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800/60 hover:text-slate-900 dark:hover:text-slate-200'
                  }`}
                >
                  <Icon className="w-4 h-4 shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </button>
              );
            })}
          </div>
        ))}
      </nav>
    </div>
  );

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#060D1A] text-slate-900 dark:text-slate-100 flex">
      {/* Desktop Sidebar */}
      <aside
        className={`hidden lg:flex flex-col shrink-0 bg-white dark:bg-[#091121] border-r border-slate-200 dark:border-slate-800/80 transition-all duration-200 ${
          collapsed ? 'w-[72px]' : 'w-[252px]'
        }`}
      >
        {sidebarContent}
      </aside>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div className="fixed inset-0 bg-black/50" onClick={() => setMobileMenuOpen(false)} />
          <aside className="relative w-64 max-w-[82vw] bg-white dark:bg-[#091121] border-r border-slate-200 dark:border-slate-800 h-full">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Column */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="sticky top-0 z-20 h-16 px-4 lg:px-8 bg-white/90 dark:bg-[#060D1A]/90 backdrop-blur border-b border-slate-200 dark:border-slate-800/80 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              onClick={() => setMobileMenuOpen(true)}
              className="lg:hidden p-2 rounded-lg text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
              aria-label="Open menu"
            >
              <Menu className="w-5 h-5" />
            </button>
            <button
              onClick={() => setSearchOpen(true)}
              className="flex items-center gap-2 px-3 py-1.5 text-xs text-slate-500 dark:text-slate-400 rounded-lg bg-slate-100 dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700 whitespace-nowrap"
            >
              <Search className="w-3.5 h-3.5" />
              <span>Search workspace...</span>
              <kbd className="hidden sm:inline font-mono text-[10px] opacity-70 ml-2">Ctrl+K</kbd>
            </button>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            <span className="hidden sm:inline text-xs font-medium text-amber-600 dark:text-amber-400 whitespace-nowrap">
              {workspace.dataMode === 'preview' ? 'Preview Mode' : 'Production Mode'}
            </span>
            <button
              onClick={() => setDarkMode((d) => !d)}
              className="p-2 rounded-lg text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              aria-label="Toggle light or dark mode"
            >
              {darkMode ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </button>
            <button
              onClick={() => navigate('notifications')}
              className="relative p-2 rounded-lg text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              aria-label="Notifications"
            >
              <Bell className="w-4 h-4" />
              {unreadCount > 0 && (
                <span className="sr-only">{unreadCount} unread notifications</span>
              )}
            </button>
          </div>
        </header>

        <main className="flex-1 p-5 lg:p-8 max-w-[1400px] w-full mx-auto">
          {route === 'dashboard' && (
            <DashboardView
              workspace={workspace}
              products={products}
              networks={networks}
              jobs={jobs}
              commissions={commissions}
              localClicks={localClicks}
              onNavigate={navigate}
            />
          )}

          {(route === 'discovery' || route === 'catalog' || route === 'deals') && (
            <ProductCatalogView
              mode={route}
              products={products}
              liveWorkspaceId={liveWorkspaceId}
              apiBaseUrl={workspace.apiBaseUrl}
              onNotify={notify}
              onProductUpdated={(updated) => {
                setProducts((prev) => {
                  const exists = prev.some((p) => p.id === updated.id);
                  return exists
                    ? prev.map((p) => (p.id === updated.id ? updated : p))
                    : [updated, ...prev];
                });
              }}
              onAddProduct={(p) => {
                setProducts((prev) => [p, ...prev]);
                notify('Added product as draft. Verify price and media rights before approving.');
              }}
              onBulkAddProducts={(items) => {
                setProducts((prev) => [...items, ...prev]);
              }}
              onToggleFavorite={(id) =>
                setProducts((prev) => prev.map((p) => (p.id === id ? { ...p, favorite: !p.favorite } : p)))
              }
              onApproveProduct={(id) => {
                setProducts((prev) =>
                  prev.map((p) =>
                    p.id === id ? { ...p, status: 'approved', verifiedAt: p.verifiedAt || new Date().toISOString() } : p
                  )
                );
                notify('Product approved for storefront and eligible promotion checks.');
              }}
              onVerifyProduct={(id) => {
                setProducts((prev) =>
                  prev.map((p) => (p.id === id ? { ...p, verifiedAt: new Date().toISOString() } : p))
                );
                notify('Product verification timestamp updated.');
              }}
            />
          )}

          {route === 'networks' && (
            <AffiliateNetworksView
              networks={networks}
              onTestNetwork={(id) => {
                const net = networks.find((n) => n.id === id);
                notify(
                  `${net?.name}: Live verification requires authorized credentials configured on the Django server.`
                );
              }}
              onSaveTag={(id, partnerTag) => {
                setNetworks((prev) =>
                  prev.map((n) => (n.id === id ? { ...n, partnerTag } : n))
                );
                notify('Partner tag saved locally. Secret credentials stay on the server.');
              }}
            />
          )}

          {route === 'content' && (
            <ContentStudioView
              workspace={workspace}
              products={products}
              drafts={drafts}
              liveWorkspaceId={liveWorkspaceId}
              onNavigate={navigate}
              onSaveDraft={(d) => setDrafts((prev) => [d, ...prev])}
              onApproveDraft={(id) =>
                setDrafts((prev) => prev.map((d) => (d.id === id ? { ...d, status: 'approved' } : d)))
              }
            />
          )}

          {route === 'media' && (
            <MediaStudioView
              workspace={workspace}
              products={products}
              drafts={drafts}
              liveWorkspaceId={liveWorkspaceId}
              onNavigate={navigate}
              onNotify={notify}
            />
          )}

          {route === 'calendar' && (
            <ContentCalendarView
              slots={slots}
              onToggleSlot={(id) =>
                setSlots((prev) => prev.map((s) => (s.id === id ? { ...s, active: !s.active } : s)))
              }
            />
          )}

          {route === 'automation' && (
            <AutomationCenterView workspace={workspace} onUpdateWorkspace={updateWorkspace} />
          )}

          {route === 'queue' && (
            <PublishingQueueView
              jobs={jobs}
              onRetryJob={(id) => {
                setJobs((prev) => prev.map((j) => (j.id === id ? { ...j, status: 'queued' } : j)));
                notify('Job re-queued safely.');
              }}
              onCancelJob={(id) => {
                setJobs((prev) =>
                  prev.map((j) => (j.id === id ? { ...j, status: 'cancelled', requiresReconciliation: false } : j))
                );
                notify('Job cancelled.');
              }}
              onReconcileJob={(id) => {
                setJobs((prev) =>
                  prev.map((j) =>
                    j.id === id ? { ...j, status: 'skipped', requiresReconciliation: false } : j
                  )
                );
                notify('Publication marked reconciled. No duplicate retry triggered.');
              }}
            />
          )}

          {route === 'analytics' && (
            <AnalyticsView
              workspace={workspace}
              commissions={commissions}
              localClicks={localClicks}
              onImportCommissions={(rows) => setCommissions((prev) => [...rows, ...prev])}
            />
          )}

          {route === 'integrations' && (
            <IntegrationsView
              workspace={workspace}
              liveWorkspaceId={liveWorkspaceId}
              liveWorkspaces={liveWorkspaces}
              oauthNotice={oauthNotice}
              onDismissOAuthNotice={() => setOauthNotice(null)}
              onLiveAuthSuccess={(email, workspaces) => {
                setSignedInEmail(email);
                setLiveWorkspaces(workspaces);
                setLiveWorkspaceId(workspaces[0]?.id ?? null);
                setWorkspace((prev) => ({
                  ...prev,
                  name: workspaces[0]?.name || prev.name,
                  dataMode: 'production',
                }));
                queryClient.invalidateQueries({ queryKey: ['workspace-products'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-drafts'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-media-assets'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-video-projects'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] });
                notify(`Connected to Django workspace: ${workspaces[0]?.name || email}`);
              }}
              onSelectLiveWorkspace={(id) => {
                setLiveWorkspaceId(id);
                const chosen = liveWorkspaces.find((w) => w.id === id);
                if (chosen) {
                  setWorkspace((prev) => ({ ...prev, name: chosen.name }));
                }
                queryClient.invalidateQueries({ queryKey: ['workspace-products'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-drafts'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-media-assets'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-video-projects'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] });
              }}
              onLiveSignOut={() => {
                setAccessToken(null);
                setLiveWorkspaces([]);
                setLiveWorkspaceId(null);
                setWorkspace((prev) => ({ ...prev, dataMode: 'preview' }));
                queryClient.removeQueries({ queryKey: ['workspace-products'] });
                queryClient.removeQueries({ queryKey: ['workspace-drafts'] });
                queryClient.removeQueries({ queryKey: ['workspace-media-assets'] });
                queryClient.removeQueries({ queryKey: ['workspace-video-projects'] });
                queryClient.removeQueries({ queryKey: ['workspace-render-jobs'] });
                notify('Signed out of Django API session.');
              }}
            />
          )}

          {route === 'notifications' && (
            <NotificationsView
              notifications={notifications}
              onMarkAllRead={() => setNotifications((prev) => prev.map((n) => ({ ...n, read: true })))}
            />
          )}

          {route === 'settings' && (
            <SettingsView
              workspace={workspace}
              onUpdateWorkspace={updateWorkspace}
              darkMode={darkMode}
              onToggleDarkMode={() => setDarkMode((d) => !d)}
            />
          )}
        </main>
      </div>

      {/* Global Search Modal */}
      {searchOpen && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-start justify-center pt-24 px-4" onClick={() => setSearchOpen(false)}>
          <div className="w-full max-w-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl overflow-hidden" onClick={(e) => e.stopPropagation()}>
            <div className="p-3 border-b border-slate-200 dark:border-slate-800 flex items-center gap-2">
              <Search className="w-4 h-4 text-slate-400" />
              <input
                autoFocus
                value={globalQuery}
                onChange={(e) => setGlobalQuery(e.target.value)}
                placeholder="Jump to page or product..."
                className="flex-1 bg-transparent text-sm focus:outline-none"
              />
            </div>
            <div className="p-2 max-h-72 overflow-y-auto space-y-2">
              <div className="space-y-0.5">
                {searchResults.pages.map((p) => (
                  <button
                    key={p.route}
                    onClick={() => navigate(p.route)}
                    className="w-full text-left px-3 py-2 text-sm rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    {p.label}
                  </button>
                ))}
              </div>
              {searchResults.products.length > 0 && (
                <div className="pt-2 border-t border-slate-200 dark:border-slate-800 space-y-0.5">
                  {searchResults.products.map((prod) => (
                    <button
                      key={prod.id}
                      onClick={() => navigate('catalog')}
                      className="w-full text-left px-3 py-2 text-xs text-slate-600 dark:text-slate-300 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800 truncate"
                    >
                      {prod.title} — {prod.merchant}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Lightweight Toast */}
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 px-4 py-2.5 text-xs font-medium rounded-lg bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 shadow-lg">
          {toast}
        </div>
      )}
    </div>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AffiliatePilotShell />
    </QueryClientProvider>
  );
}
