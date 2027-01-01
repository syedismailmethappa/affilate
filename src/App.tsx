import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  ArrowRight,
  BarChart3,
  Bell,
  Calendar,
  ChevronLeft,
  ChevronRight,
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
  Plus,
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
  WorkspaceApiRecord,
  WorkspaceConfig,
} from './types';
import {
  createOrUpdateAffiliateAccount,
  fetchAffiliateAccounts,
  fetchAffiliateNetworks,
  fetchCuelinksCampaigns,
  fetchWorkspaceDetail,
  setAccessToken,
  testAffiliateAccountConnection,
  updateAffiliateAccountTag,
} from './lib/api';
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
import { ToastItem, ToastStack } from './components/ui';

const queryClient = new QueryClient();

interface NavItem {
  route: AppRoute;
  label: string;
  shortLabel?: string;
  icon: React.ComponentType<{ className?: string }>;
  shortcut?: string;
}

const NAV_GROUPS: Array<{ title: string; items: NavItem[] }> = [
  {
    title: 'Overview',
    items: [{ route: 'dashboard', label: 'Dashboard', icon: LayoutDashboard, shortcut: 'G D' }],
  },
  {
    title: 'Commerce',
    items: [
      { route: 'discovery', label: 'Product Discovery', shortLabel: 'Discover', icon: Compass },
      { route: 'catalog', label: 'Product Catalog', shortLabel: 'Catalog', icon: Package, shortcut: 'G C' },
      { route: 'networks', label: 'Affiliate Networks', shortLabel: 'Networks', icon: Network },
      { route: 'deals', label: 'Deals & Offers', shortLabel: 'Deals', icon: Tag },
      { route: 'storefront', label: 'Public Storefront', shortLabel: 'Store', icon: Globe },
    ],
  },
  {
    title: 'Content',
    items: [
      { route: 'content', label: 'AI Content Studio', shortLabel: 'Content', icon: Sparkles },
      { route: 'media', label: 'Image & Reel Studio', shortLabel: 'Studio', icon: Video, shortcut: 'G M' },
      { route: 'calendar', label: 'Content Calendar', shortLabel: 'Calendar', icon: Calendar },
    ],
  },
  {
    title: 'Automation',
    items: [
      { route: 'automation', label: 'Automation Center', shortLabel: 'Pipeline', icon: Cpu },
      { route: 'queue', label: 'Publishing Queue', shortLabel: 'Queue', icon: ListChecks, shortcut: 'G Q' },
    ],
  },
  {
    title: 'Performance',
    items: [{ route: 'analytics', label: 'Analytics & Reports', shortLabel: 'Analytics', icon: BarChart3 }],
  },
  {
    title: 'Workspace',
    items: [
      { route: 'integrations', label: 'Integrations', icon: Link2, shortcut: 'G I' },
      { route: 'notifications', label: 'Notifications', icon: Bell },
      { route: 'settings', label: 'Settings', icon: Settings, shortcut: 'G S' },
    ],
  },
];

const FLAT_NAV = NAV_GROUPS.flatMap((g) => g.items.map((item) => ({ ...item, group: g.title })));

interface PaletteEntry {
  id: string;
  label: string;
  meta: string;
  shortcut?: string;
  kind: 'page' | 'product' | 'action';
  action: () => void;
}

function inferToastTone(message: string): ToastItem['tone'] {
  if (/error|failed|unable|invalid|blocked|denied|cannot/i.test(message)) return 'error';
  if (/warning|pending|missing|suppressed|verify|caution/i.test(message)) return 'warning';
  if (/saved|connected|approved|uploaded|queued|published|copied|updated|added|created|reconciled|signed out/i.test(message))
    return 'success';
  return 'info';
}

function AffiliatePilotShell() {
  const [route, setRoute] = useState<AppRoute>('landing');
  const [darkMode, setDarkMode] = useState(true);
  const [collapsed, setCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [globalQuery, setGlobalQuery] = useState('');
  const [activePaletteIdx, setActivePaletteIdx] = useState(0);
  const [signedInEmail, setSignedInEmail] = useState<string | null>(null);
  const [liveWorkspaces, setLiveWorkspaces] = useState<DjangoWorkspaceSummary[]>([]);
  const [liveWorkspaceId, setLiveWorkspaceId] = useState<string | null>(null);
  const [oauthNotice, setOauthNotice] = useState<{ status: string; message: string } | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [openAddProductNonce, setOpenAddProductNonce] = useState(0);
  const [queueInitialTab, setQueueInitialTab] = useState<'review' | 'scheduled' | 'jobs'>('review');

  const [workspace, setWorkspace] = useState<WorkspaceConfig>(INITIAL_WORKSPACE);
  const [products, setProducts] = useState<Product[]>(PREVIEW_PRODUCTS);
  const [networks, setNetworks] = useState<AffiliateNetworkAccount[]>(PREVIEW_NETWORKS);
  const [drafts, setDrafts] = useState<ContentDraft[]>(PREVIEW_DRAFTS);
  const [slots, setSlots] = useState<PublishingSlot[]>(PREVIEW_SLOTS);
  const [jobs, setJobs] = useState<AutomationJob[]>(PREVIEW_JOBS);
  const [commissions, setCommissions] = useState<CommissionRecord[]>(PREVIEW_COMMISSIONS);
  const [notifications, setNotifications] = useState<NotificationItem[]>(PREVIEW_NOTIFICATIONS);
  const [localClicks, setLocalClicks] = useState(0);

  const gPrefixRef = useRef<number>(0);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const notify = useCallback((msg: string, explicitTone?: ToastItem['tone']) => {
    const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const tone = explicitTone || inferToastTone(msg);
    setToasts((prev) => [{ id, tone, title: msg }, ...prev].slice(0, 4));
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 3800);
  }, []);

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
    } else if (params.get('storefront')) {
      setRoute('storefront');
    }
  }, []);

  const navigate = useCallback((next: AppRoute) => {
    setRoute(next);
    setMobileMenuOpen(false);
    setSearchOpen(false);
    setGlobalQuery('');
    setActivePaletteIdx(0);
  }, []);

  // Keyboard shortcuts: Ctrl/Cmd+K command palette + G-prefixed quick navigation
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setSearchOpen((prev) => !prev);
        setActivePaletteIdx(0);
        return;
      }
      if (e.key === 'Escape') {
        setSearchOpen(false);
        setMobileMenuOpen(false);
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target as HTMLElement | null)?.isContentEditable) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const key = e.key.toLowerCase();
      if (key === 'g') {
        gPrefixRef.current = Date.now();
        return;
      }
      if (Date.now() - gPrefixRef.current < 900) {
        gPrefixRef.current = 0;
        const map: Record<string, AppRoute> = {
          d: 'dashboard',
          c: 'catalog',
          m: 'media',
          q: 'queue',
          i: 'integrations',
          s: 'settings',
        };
        if (map[key]) {
          e.preventDefault();
          navigate(map[key]);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [navigate]);

  const unreadCount = notifications.filter((n) => !n.read).length;
  const activeRouteMeta = FLAT_NAV.find((item) => item.route === route);
  const isLive = Boolean(liveWorkspaceId);

  const paletteEntries = useMemo<PaletteEntry[]>(() => {
    const q = globalQuery.trim().toLowerCase();
    const quickActions: PaletteEntry[] = [
      {
        id: 'act-add-product',
        label: 'Add new product',
        meta: 'Action · Product Catalog',
        kind: 'action',
        action: () => {
          navigate('catalog');
          setOpenAddProductNonce((n) => n + 1);
        },
      },
      {
        id: 'act-studio',
        label: 'Create music-only Reel',
        meta: 'Action · Image & Reel Studio',
        kind: 'action',
        action: () => navigate('media'),
      },
      {
        id: 'act-theme',
        label: darkMode ? 'Switch to light theme' : 'Switch to dark theme',
        meta: 'Preference · Appearance',
        kind: 'action',
        action: () => {
          setDarkMode((d) => !d);
          setSearchOpen(false);
        },
      },
      {
        id: 'act-storefront',
        label: 'Open Public Storefront',
        meta: 'View · Customer-facing storefront',
        kind: 'action',
        action: () => navigate('storefront'),
      },
    ];

    const pageEntries: PaletteEntry[] = FLAT_NAV.map((p) => ({
      id: `page-${p.route}`,
      label: p.label,
      meta: `Page · ${p.group}`,
      shortcut: p.shortcut,
      kind: 'page',
      action: () => navigate(p.route),
    }));

    const productPool = isLive ? [] : products;
    const productEntries: PaletteEntry[] = productPool.map((prod) => ({
      id: `prod-${prod.id}`,
      label: prod.title,
      meta: `Product · ${prod.merchant}`,
      kind: 'product',
      action: () => navigate('catalog'),
    }));

    if (!q) {
      return [...quickActions.slice(0, 3), ...pageEntries.slice(0, 7), ...productEntries.slice(0, 3)];
    }

    return [...quickActions, ...pageEntries, ...productEntries].filter(
      (entry) =>
        entry.label.toLowerCase().includes(q) || entry.meta.toLowerCase().includes(q)
    );
  }, [globalQuery, darkMode, isLive, products, navigate]);

  const handlePaletteKeyDown = (e: React.KeyboardEvent) => {
    if (paletteEntries.length === 0) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActivePaletteIdx((idx) => (idx + 1) % paletteEntries.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActivePaletteIdx((idx) => (idx - 1 + paletteEntries.length) % paletteEntries.length);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      paletteEntries[activePaletteIdx]?.action();
    }
  };

  const updateWorkspace = (patch: Partial<WorkspaceConfig>) => {
    setWorkspace((prev) => ({ ...prev, ...patch }));
  };

  const syncWorkspaceFromApi = useCallback((record: WorkspaceApiRecord) => {
    const sg = record.publishing_safeguards;
    setWorkspace((prev) => ({
      ...prev,
      name: record.name || prev.name,
      slug: record.slug || prev.slug,
      timezone: record.timezone || prev.timezone,
      currency: record.currency || prev.currency,
      previewMode: record.preview_mode,
      role: record.role ?? prev.role,
      globalPause: record.global_pause,
      automationEnabled: record.automation_enabled,
      dryRun: sg ? sg.server.dry_run : prev.dryRun,
      allowLivePublishing: sg ? sg.server.allow_live_publishing : prev.allowLivePublishing,
      scheduledLivePublishing: sg ? sg.server.enable_scheduled_live_publishing : prev.scheduledLivePublishing,
      serverAutomationEnabled: sg ? sg.server.automation_enabled : prev.serverAutomationEnabled,
      publishingSafeguards: sg ?? prev.publishingSafeguards,
      maxImagesPerDay: record.max_images_per_day,
      maxReelsPerDay: record.max_reels_per_day,
      prepLeadMinutes: record.prep_lead_minutes,
      blockRenderWithoutRights: record.block_render_without_media_rights,
      disclosureEn: record.affiliate_disclosure_en || prev.disclosureEn,
      disclosureTa: record.affiliate_disclosure_ta || prev.disclosureTa,
    }));
  }, []);

  useEffect(() => {
    if (!liveWorkspaceId || !workspace.apiBaseUrl) return;
    let cancelled = false;
    fetchWorkspaceDetail(workspace.apiBaseUrl, liveWorkspaceId)
      .then((record) => {
        if (!cancelled) {
          syncWorkspaceFromApi(record);
          queryClient.setQueryData(['workspace-detail', workspace.apiBaseUrl, liveWorkspaceId], record);
        }
      })
      .catch(() => {
        // Keep safe defaults until user signs in or backend becomes reachable.
      });
    return () => {
      cancelled = true;
    };
  }, [liveWorkspaceId, workspace.apiBaseUrl, syncWorkspaceFromApi]);

  const loadLiveNetworks = useCallback(async () => {
    if (!liveWorkspaceId || !workspace.apiBaseUrl) return;
    try {
      const [netRecords, accRecords] = await Promise.all([
        fetchAffiliateNetworks(workspace.apiBaseUrl),
        fetchAffiliateAccounts(workspace.apiBaseUrl, liveWorkspaceId),
      ]);
      const mapped: AffiliateNetworkAccount[] = netRecords.map((net) => {
        const acc = accRecords.find((a) => a.network === net.id || a.network_slug === net.slug);
        return {
          id: net.id,
          accountId: acc?.id,
          slug: net.slug,
          name: net.name,
          region: net.region,
          supportsApi: net.supports_api,
          supportsReportingApi: net.supports_reporting_api,
          supportsCsvImport: net.supports_csv_import,
          rateLimitPerMin: net.rate_limit_per_minute,
          status: (acc?.status as AffiliateNetworkAccount['status']) || 'not_configured',
          detailStatus: acc?.status === 'connected' ? 'connected' : undefined,
          lastSyncedAt: acc?.last_synced_at || undefined,
          lastVerifiedAt: acc?.last_verified_at || undefined,
          lastError: acc?.last_error || undefined,
          partnerTag: acc?.partner_tag || '',
          credentialsConfigured: Boolean(acc?.id),
          note: net.pricing_note || net.disclosure_note || `Official ${net.name} integration adapter.`,
          pricingTier: net.pricing_tier || acc?.pricing_tier,
          isOptionalPaidIntegration: net.is_optional_paid_integration,
          freeOperationAvailable: net.free_operation_available ?? acc?.free_operation_available,
          productFeedAvailable: net.product_feed_available ?? acc?.product_feed_available,
          productImagesAvailable: net.product_images_available ?? acc?.product_images_available,
          rateLimitRemaining: acc?.rate_limit_remaining ?? null,
        };
      });
      setNetworks(mapped);
    } catch (err) {
      notify(
        err instanceof Error ? err.message : 'Failed to load affiliate networks from Django backend.',
        'error'
      );
    }
  }, [liveWorkspaceId, workspace.apiBaseUrl, notify]);

  useEffect(() => {
    if (isLive) {
      loadLiveNetworks();
    }
  }, [isLive, loadLiveNetworks]);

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
        products={isLive ? [] : products}
        liveWorkspaceId={liveWorkspaceId}
        onBack={() => navigate(signedInEmail ? 'dashboard' : 'landing')}
        onOutboundClick={(product) => {
          setLocalClicks((c) => c + 1);
          notify(`Recorded local outbound click for ${product.title}.`, 'info');
        }}
      />
    );
  }

  const sidebarContent = (
    <div className="flex flex-col h-full select-none">
      <div className="h-16 px-4 flex items-center justify-between border-b border-slate-200/90 dark:border-slate-800/80 shrink-0">
        {!collapsed ? (
          <button
            onClick={() => navigate('landing')}
            className="flex items-center gap-2.5 min-w-0 text-left"
          >
            <span className="w-7 h-7 rounded-lg bg-gradient-to-br from-emerald-500 to-blue-600 text-white flex items-center justify-center text-xs font-extrabold shrink-0">
              AP
            </span>
            <div className="min-w-0">
              <p className="text-sm font-bold tracking-tight text-slate-900 dark:text-slate-50 truncate leading-tight">
                AffiliatePilot AI
              </p>
              <p className="text-[10px] text-slate-500 dark:text-slate-400 truncate leading-tight">
                {workspace.name}
              </p>
            </div>
          </button>
        ) : (
          <button
            onClick={() => navigate('landing')}
            title="AffiliatePilot AI"
            className="mx-auto w-8 h-8 rounded-lg bg-gradient-to-br from-emerald-500 to-blue-600 text-white flex items-center justify-center text-xs font-extrabold"
          >
            AP
          </button>
        )}
        <button
          onClick={() => setMobileMenuOpen(false)}
          className="lg:hidden p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
          aria-label="Close navigation"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      <nav className="flex-1 overflow-y-auto px-2.5 py-4 space-y-5" aria-label="Primary navigation">
        {NAV_GROUPS.map((group) => (
          <div key={group.title} className="space-y-0.5">
            {!collapsed && (
              <p className="px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400 dark:text-slate-500">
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
                  title={collapsed ? `${item.label}${item.shortcut ? ` (${item.shortcut})` : ''}` : undefined}
                  aria-current={active ? 'page' : undefined}
                  className={`group relative w-full flex items-center ${
                    collapsed ? 'justify-center px-2' : 'justify-between px-2.5'
                  } py-2 rounded-lg text-[13px] transition-colors ${
                    active
                      ? 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-400 font-semibold'
                      : 'text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800/60 hover:text-slate-900 dark:hover:text-slate-100'
                  }`}
                >
                  <span className="flex items-center gap-2.5 min-w-0">
                    <Icon className="w-4 h-4 shrink-0" />
                    {!collapsed && <span className="truncate whitespace-nowrap">{item.label}</span>}
                  </span>
                  {!collapsed && item.route === 'notifications' && unreadCount > 0 && (
                    <span className="text-[11px] font-mono tabular-nums text-emerald-600 dark:text-emerald-400 font-semibold">
                      {unreadCount}
                    </span>
                  )}
                  {collapsed && (
                    <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity fixed left-[74px] z-40 px-2.5 py-1 rounded-md bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 text-xs font-medium whitespace-nowrap shadow-md">
                      {item.label}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      {/* Bottom collapse toggle + compact mode note */}
      <div className="border-t border-slate-200/90 dark:border-slate-800/80 p-2.5 shrink-0 hidden lg:flex items-center justify-between gap-2">
        {!collapsed && (
          <div className="min-w-0 px-1.5">
            <p className="text-[11px] font-medium text-slate-600 dark:text-slate-300 truncate">
              {isLive ? 'Live Django API' : 'Preview Workspace'}
            </p>
            <p className="text-[10px] text-slate-500 dark:text-slate-400 font-mono truncate">
              {workspace.dryRun ? 'DRY_RUN=true' : 'LIVE'}
            </p>
          </div>
        )}
        <button
          onClick={() => setCollapsed((c) => !c)}
          className="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-slate-900 dark:hover:text-slate-100 ml-auto"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          <ChevronLeft className={`w-4 h-4 transition-transform duration-200 ${collapsed ? 'rotate-180' : ''}`} />
        </button>
      </div>
    </div>
  );

  const mobileTabs: Array<{ route: AppRoute; label: string; icon: React.ComponentType<{ className?: string }> }> = [
    { route: 'dashboard', label: 'Home', icon: LayoutDashboard },
    { route: 'discovery', label: 'Discover', icon: Compass },
    { route: 'media', label: 'Studio', icon: Video },
    { route: 'queue', label: 'Queue', icon: ListChecks },
  ];

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#060D1A] text-slate-900 dark:text-slate-100 flex">
      {/* Desktop Sidebar */}
      <aside
        className={`hidden lg:flex flex-col shrink-0 sticky top-0 h-screen bg-white dark:bg-[#091121] border-r border-slate-200/90 dark:border-slate-800/80 transition-[width] duration-200 ${
          collapsed ? 'w-[68px]' : 'w-[248px]'
        }`}
      >
        {sidebarContent}
      </aside>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div className="fixed inset-0 bg-slate-950/55" onClick={() => setMobileMenuOpen(false)} />
          <aside className="relative w-64 max-w-[84vw] bg-white dark:bg-[#091121] border-r border-slate-200 dark:border-slate-800 h-full">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main Column */}
      <div className="flex-1 flex flex-col min-w-0 pb-16 lg:pb-0">
        <header className="sticky top-0 z-20 h-14 px-4 lg:px-8 bg-white/90 dark:bg-[#060D1A]/90 backdrop-blur-md border-b border-slate-200/90 dark:border-slate-800/80 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <button
              onClick={() => setMobileMenuOpen(true)}
              className="lg:hidden p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 shrink-0"
              aria-label="Open menu"
            >
              <Menu className="w-5 h-5" />
            </button>

            <div className="hidden md:flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400 min-w-0">
              <span className="truncate max-w-[140px]">{workspace.name}</span>
              <ChevronRight className="w-3.5 h-3.5 shrink-0 opacity-60" />
              <span className="font-medium text-slate-900 dark:text-slate-100 truncate whitespace-nowrap">
                {activeRouteMeta?.label || 'Workspace'}
              </span>
            </div>

            <button
              onClick={() => {
                setSearchOpen(true);
                setActivePaletteIdx(0);
              }}
              className="flex items-center gap-2 px-3 py-1.5 text-xs text-slate-500 dark:text-slate-400 rounded-lg bg-slate-100/90 dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700 whitespace-nowrap md:ml-3"
            >
              <Search className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden sm:inline">Search or jump to...</span>
              <kbd className="hidden sm:inline font-mono text-[10px] opacity-70 ml-2">Ctrl+K</kbd>
            </button>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2.5 shrink-0">
            <span
              className={`hidden sm:inline text-xs font-medium whitespace-nowrap ${
                isLive || workspace.dataMode === 'production'
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : 'text-amber-600 dark:text-amber-400'
              }`}
            >
              {isLive ? 'Live Workspace' : workspace.dataMode === 'production' ? 'Production Mode' : 'Preview Mode'}
            </span>
            <button
              onClick={() => {
                navigate('catalog');
                setOpenAddProductNonce((n) => n + 1);
              }}
              className="hidden sm:inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white whitespace-nowrap shrink-0 transition-colors"
            >
              <Plus className="w-3.5 h-3.5" />
              Add Product
            </button>
            <button
              onClick={() => setDarkMode((d) => !d)}
              className="p-2 rounded-lg text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors"
              aria-label="Toggle light or dark mode"
              title={darkMode ? 'Switch to light mode' : 'Switch to dark mode'}
            >
              {darkMode ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </button>
            <button
              onClick={() => navigate('notifications')}
              className="inline-flex items-center gap-1 px-2 py-1.5 rounded-lg text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors"
              aria-label="Notifications"
            >
              <Bell className="w-4 h-4" />
              {unreadCount > 0 && (
                <span className="text-[11px] font-mono tabular-nums font-semibold text-emerald-600 dark:text-emerald-400">
                  {unreadCount}
                </span>
              )}
            </button>
          </div>
        </header>

        <main key={route} className="animate-page-enter flex-1 p-4 sm:p-6 lg:p-8 max-w-[1440px] w-full mx-auto">
          {route === 'dashboard' && (
            <DashboardView
              workspace={workspace}
              products={products}
              networks={networks}
              jobs={jobs}
              drafts={drafts}
              slots={slots}
              commissions={commissions}
              localClicks={localClicks}
              liveWorkspaceId={liveWorkspaceId}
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
              openAddTrigger={openAddProductNonce}
              onNavigate={navigate}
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
              onDeleteProduct={(id) => {
                setProducts((prev) => prev.filter((p) => p.id !== id));
                notify('Product removed from local catalog.');
              }}
            />
          )}

          {route === 'networks' && (
            <AffiliateNetworksView
              networks={networks}
              onTestNetwork={async (id) => {
                const net = networks.find((n) => n.id === id);
                if (!net) return;
                if (!isLive || !liveWorkspaceId) {
                  notify(`Connect to the Django backend to run live verification for ${net.name}.`, 'error');
                  return;
                }
                try {
                  const accRecords = await fetchAffiliateAccounts(workspace.apiBaseUrl, liveWorkspaceId);
                  let acc = accRecords.find(
                    (a) => a.id === net.accountId || a.network === net.id || a.network_slug === net.slug
                  );
                  if (!acc) {
                    acc = await createOrUpdateAffiliateAccount(workspace.apiBaseUrl, {
                      workspace: liveWorkspaceId,
                      network: net.id,
                      account_label: `${net.name} Primary Account`,
                      partner_tag: net.partnerTag || '',
                    });
                  }
                  const res = await testAffiliateAccountConnection(workspace.apiBaseUrl, acc.id);
                  setNetworks((prev) =>
                    prev.map((item) =>
                      item.id === net.id
                        ? {
                            ...item,
                            accountId: acc.id,
                            status: (res.status as AffiliateNetworkAccount['status']) || item.status,
                            detailStatus: res.detail_status || res.status,
                            pricingTier: res.pricing_tier || item.pricingTier,
                            freeOperationAvailable:
                              res.free_operation_available ?? item.freeOperationAvailable,
                            productFeedAvailable:
                              res.product_feed_available ?? item.productFeedAvailable,
                            productImagesAvailable:
                              res.product_images_available ?? item.productImagesAvailable,
                            rateLimitRemaining: res.rate_limit_remaining ?? item.rateLimitRemaining,
                            lastVerifiedAt: res.last_verified_at || item.lastVerifiedAt,
                            lastError: res.connected ? undefined : res.message,
                            scopes: res.scopes,
                            partnerTag: res.publisher_id || item.partnerTag,
                          }
                        : item
                    )
                  );
                  notify(
                    res.message,
                    res.connected
                      ? 'success'
                      : res.status === 'disabled_by_default'
                      ? 'info'
                      : 'error'
                  );
                  await loadLiveNetworks();
                } catch (err) {
                  notify(err instanceof Error ? err.message : 'Connection test failed.', 'error');
                }
              }}
              onSaveTag={async (id, partnerTag) => {
                const net = networks.find((n) => n.id === id);
                if (!net) return;
                if (!isLive || !liveWorkspaceId) {
                  notify(`Connect to the Django backend to persist ${net.name} tracking ID in Neon.`, 'error');
                  return;
                }
                try {
                  const accRecords = await fetchAffiliateAccounts(workspace.apiBaseUrl, liveWorkspaceId);
                  const acc = accRecords.find(
                    (a) => a.id === net.accountId || a.network === net.id || a.network_slug === net.slug
                  );
                  if (acc) {
                    await updateAffiliateAccountTag(workspace.apiBaseUrl, acc.id, partnerTag.trim());
                  } else {
                    await createOrUpdateAffiliateAccount(workspace.apiBaseUrl, {
                      workspace: liveWorkspaceId,
                      network: net.id,
                      account_label: `${net.name} Primary Account`,
                      partner_tag: partnerTag.trim(),
                    });
                  }
                  notify(`Partner tag saved in Neon for ${net.name}.`, 'success');
                  await loadLiveNetworks();
                } catch (err) {
                  notify(err instanceof Error ? err.message : 'Failed to save tracking tag in Neon.', 'error');
                }
              }}
              onFetchCuelinksCampaigns={async (netId, opts) => {
                const net = networks.find((n) => n.id === netId);
                if (!net) {
                  throw new Error('Cuelinks network record not found.');
                }
                if (!isLive || !liveWorkspaceId) {
                  throw new Error('Connect to the Django backend to fetch live Cuelinks campaigns.');
                }
                const accRecords = await fetchAffiliateAccounts(workspace.apiBaseUrl, liveWorkspaceId);
                const acc = accRecords.find(
                  (a) => a.id === net.accountId || a.network === net.id || a.network_slug === net.slug
                );
                if (!acc) {
                  throw new Error('No persisted Cuelinks account found in Neon. Save your Publisher ID first.');
                }
                return fetchCuelinksCampaigns(workspace.apiBaseUrl, acc.id, {
                  q: opts?.q,
                  perPage: 50,
                  eligibleOnly: opts?.eligibleOnly,
                });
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
              onOpenReviewQueue={() => {
                setQueueInitialTab('review');
                navigate('queue');
              }}
              onNotify={notify}
              onSaveDraft={(d) => {
                setDrafts((prev) => [d, ...prev]);
              }}
              onApproveDraft={(id) => {
                setDrafts((prev) => prev.map((d) => (d.id === id ? { ...d, status: 'approved' } : d)));
                notify('Draft approved locally (Preview Mode).');
              }}
            />
          )}

          {route === 'media' && (
            <MediaStudioView
              workspace={workspace}
              products={products}
              drafts={drafts}
              liveWorkspaceId={liveWorkspaceId}
              onNavigate={navigate}
              onOpenReviewQueue={() => {
                setQueueInitialTab('review');
                navigate('queue');
              }}
              onNotify={notify}
            />
          )}

          {route === 'calendar' && (
            <ContentCalendarView
              slots={slots}
              products={isLive ? [] : products}
              liveWorkspaceId={liveWorkspaceId}
              apiBaseUrl={workspace.apiBaseUrl}
              maxImagesPerDay={workspace.maxImagesPerDay}
              maxReelsPerDay={workspace.maxReelsPerDay}
              onToggleSlot={(id) =>
                setSlots((prev) => prev.map((s) => (s.id === id ? { ...s, active: !s.active } : s)))
              }
              onRescheduleSlot={(id, dayOfWeek, timeIst) => {
                setSlots((prev) =>
                  prev.map((s) => (s.id === id ? { ...s, dayOfWeek, timeIst } : s))
                );
                notify(`Slot rescheduled to ${dayOfWeek} · ${timeIst} IST.`, 'info');
              }}
            />
          )}

          {route === 'automation' && (
            <AutomationCenterView
              workspace={workspace}
              liveWorkspaceId={liveWorkspaceId}
              products={isLive ? [] : products}
              drafts={isLive ? [] : drafts}
              jobs={isLive ? [] : jobs}
              onUpdateWorkspace={updateWorkspace}
              onWorkspaceSynced={syncWorkspaceFromApi}
              onNotify={notify}
              onNavigate={navigate}
            />
          )}

          {route === 'queue' && (
            <PublishingQueueView
              jobs={jobs}
              drafts={drafts}
              liveWorkspaceId={liveWorkspaceId}
              apiBaseUrl={workspace.apiBaseUrl}
              dryRun={workspace.dryRun}
              maxImagesPerDay={workspace.maxImagesPerDay}
              maxReelsPerDay={workspace.maxReelsPerDay}
              initialTab={queueInitialTab}
              onNotify={notify}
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
              products={isLive ? [] : products}
              jobs={isLive ? [] : jobs}
              commissions={isLive ? [] : commissions}
              localClicks={localClicks}
              liveWorkspaceId={liveWorkspaceId}
              onImportCommissions={(rows) => {
                setCommissions((prev) => [...rows, ...prev]);
                notify(`Imported ${rows.length} commission row(s).`);
              }}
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
                queryClient.invalidateQueries({ queryKey: ['workspace-scheduled-posts'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] });
                queryClient.invalidateQueries({ queryKey: ['integrations-status'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-detail'] });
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
                queryClient.invalidateQueries({ queryKey: ['workspace-scheduled-posts'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] });
                queryClient.invalidateQueries({ queryKey: ['integrations-status'] });
                queryClient.invalidateQueries({ queryKey: ['workspace-detail'] });
              }}
              onLiveSignOut={() => {
                setAccessToken(null);
                setLiveWorkspaces([]);
                setLiveWorkspaceId(null);
                setWorkspace((prev) => ({
                  ...prev,
                  dataMode: 'preview',
                  previewMode: true,
                  globalPause: true,
                  automationEnabled: false,
                  publishingSafeguards: null,
                  role: null,
                }));
                queryClient.removeQueries({ queryKey: ['workspace-products'] });
                queryClient.removeQueries({ queryKey: ['workspace-drafts'] });
                queryClient.removeQueries({ queryKey: ['workspace-media-assets'] });
                queryClient.removeQueries({ queryKey: ['workspace-video-projects'] });
                queryClient.removeQueries({ queryKey: ['workspace-scheduled-posts'] });
                queryClient.removeQueries({ queryKey: ['workspace-render-jobs'] });
                queryClient.removeQueries({ queryKey: ['integrations-status'] });
                queryClient.removeQueries({ queryKey: ['workspace-detail'] });
                notify('Signed out of Django API session.');
              }}
            />
          )}

          {route === 'notifications' && (
            <NotificationsView
              notifications={notifications}
              onMarkAllRead={() => {
                setNotifications((prev) => prev.map((n) => ({ ...n, read: true })));
                notify('All notifications marked read.');
              }}
              onMarkRead={(id) =>
                setNotifications((prev) =>
                  prev.map((n) => (n.id === id ? { ...n, read: true } : n))
                )
              }
            />
          )}

          {route === 'settings' && (
            <SettingsView
              workspace={workspace}
              liveWorkspaceId={liveWorkspaceId}
              onUpdateWorkspace={updateWorkspace}
              onWorkspaceSynced={syncWorkspaceFromApi}
              darkMode={darkMode}
              onToggleDarkMode={() => setDarkMode((d) => !d)}
              signedInEmail={signedInEmail}
              onNotify={notify}
            />
          )}
        </main>
      </div>

      {/* Mobile Bottom Navigation */}
      <nav
        className="lg:hidden fixed bottom-0 inset-x-0 z-30 h-16 bg-white/95 dark:bg-[#091121]/95 backdrop-blur border-t border-slate-200 dark:border-slate-800/90 grid grid-cols-5"
        aria-label="Mobile navigation"
      >
        {mobileTabs.map((tab) => {
          const Icon = tab.icon;
          const active = route === tab.route;
          return (
            <button
              key={tab.route}
              onClick={() => navigate(tab.route)}
              className={`flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium transition-colors ${
                active
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : 'text-slate-500 dark:text-slate-400'
              }`}
            >
              <Icon className="w-4 h-4" />
              <span className="truncate">{tab.label}</span>
            </button>
          );
        })}
        <button
          onClick={() => setMobileMenuOpen(true)}
          className="flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium text-slate-500 dark:text-slate-400"
        >
          <Menu className="w-4 h-4" />
          <span>More</span>
        </button>
      </nav>

      {/* Global Command Palette (Ctrl+K) */}
      {searchOpen && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-[2px] flex items-start justify-center pt-[14vh] px-4"
          onClick={() => setSearchOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-label="Command palette"
        >
          <div
            className="w-full max-w-xl bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl overflow-hidden shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-3 border-b border-slate-200 dark:border-slate-800 flex items-center gap-2.5">
              <Search className="w-4 h-4 text-slate-400 shrink-0" />
              <input
                autoFocus
                value={globalQuery}
                onChange={(e) => {
                  setGlobalQuery(e.target.value);
                  setActivePaletteIdx(0);
                }}
                onKeyDown={handlePaletteKeyDown}
                placeholder="Type a command, page, or product..."
                className="flex-1 bg-transparent text-sm text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none"
              />
              <kbd className="font-mono text-[10px] text-slate-400 px-1.5 py-0.5 rounded border border-slate-200 dark:border-slate-700">
                ESC
              </kbd>
            </div>
            <div className="p-2 max-h-[360px] overflow-y-auto space-y-0.5">
              {paletteEntries.length === 0 ? (
                <p className="px-3 py-8 text-center text-xs text-slate-500 dark:text-slate-400">
                  No matching pages, actions, or products.
                </p>
              ) : (
                paletteEntries.map((entry, idx) => {
                  const selected = idx === activePaletteIdx;
                  return (
                    <button
                      key={entry.id}
                      onMouseEnter={() => setActivePaletteIdx(idx)}
                      onClick={entry.action}
                      className={`w-full flex items-center justify-between gap-3 px-3 py-2.5 rounded-lg text-left transition-colors ${
                        selected
                          ? 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-300'
                          : 'text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800/70'
                      }`}
                    >
                      <div className="min-w-0">
                        <p className="text-sm font-medium truncate">{entry.label}</p>
                        <p className="text-[11px] text-slate-500 dark:text-slate-400 truncate">
                          {entry.meta}
                        </p>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        {entry.shortcut && (
                          <kbd className="font-mono text-[10px] text-slate-400">
                            {entry.shortcut}
                          </kbd>
                        )}
                        <ArrowRight className="w-3.5 h-3.5 opacity-50" />
                      </div>
                    </button>
                  );
                })
              )}
            </div>
            <div className="px-4 py-2 border-t border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-[#091121] flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
              <span>Arrow keys to navigate · Enter to open</span>
              <span className="font-mono">G D · G C · G M · G Q · G I</span>
            </div>
          </div>
        </div>
      )}

      {/* Toast Stack */}
      <ToastStack toasts={toasts} onDismiss={dismissToast} />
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
