import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Check,
  CheckCircle2,
  Circle,
  Clock,
  Copy,
  ImagePlus,
  LayoutGrid,
  Link2,
  List,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Star,
  Trash2,
  Upload,
  Video,
  X,
} from 'lucide-react';
import {
  AffiliateNetworkAccount,
  AppRoute,
  MediaRightsStatus,
  Product,
  ProductCategory,
} from '../types';
import {
  approveWorkspaceProduct,
  createWorkspaceProduct,
  type CuelinksCampaign,
  type CuelinksCampaignsResponse,
  deleteProductMedia,
  deleteWorkspaceProduct,
  fetchWorkspaceProducts,
  generateAffiliateLink,
  importWorkspaceProductsCsv,
  setPrimaryProductMedia,
  updateWorkspaceProduct,
  uploadProductMedia,
  verifyWorkspaceProduct,
} from '../lib/api';
import {
  formatCurrency,
  getPublicPriceLabel,
  isProductPriceRestricted,
  isSafeHttpUrl,
} from '../lib/validators';
import { computeProductReadiness } from '../lib/templates';
import { Drawer, PageHeader, ReadinessMeter, SafeImage, StatCard } from './ui';
import { DiscoveryDashboardPanel } from './DiscoveryDashboardPanel';

interface CatalogProps {
  mode: 'discovery' | 'catalog' | 'deals';
  products: Product[];
  liveWorkspaceId?: string | null;
  apiBaseUrl?: string;
  openAddTrigger?: number;
  onNavigate?: (route: AppRoute) => void;
  onNotify?: (msg: string) => void;
  onProductUpdated?: (product: Product) => void;
  onAddProduct: (product: Product) => void;
  onBulkAddProducts: (items: Product[]) => void;
  onToggleFavorite: (id: string) => void;
  onApproveProduct: (id: string) => void;
  onVerifyProduct: (id: string) => void;
  onDeleteProduct?: (id: string) => void;
}

const CATEGORIES: ProductCategory[] = [
  'electronics',
  'smartphones',
  'computers',
  'fashion',
  'home_kitchen',
  'books',
  'accessories',
  'beauty',
  'other',
];

export function ProductCatalogView({
  mode,
  products,
  liveWorkspaceId,
  apiBaseUrl,
  openAddTrigger,
  onNavigate,
  onNotify,
  onProductUpdated,
  onAddProduct,
  onBulkAddProducts,
  onToggleFavorite,
  onApproveProduct,
  onVerifyProduct,
  onDeleteProduct,
}: CatalogProps) {
  const queryClient = useQueryClient();
  const isLive = Boolean(liveWorkspaceId && apiBaseUrl);

  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [sortBy, setSortBy] = useState<'recent' | 'price_asc' | 'price_desc' | 'readiness'>('recent');
  const [viewMode, setViewMode] = useState<'grid' | 'list'>('grid');
  const [detailProductId, setDetailProductId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [partnerTagInput, setPartnerTagInput] = useState('');
  const [generatedLinkResult, setGeneratedLinkResult] = useState<{
    shortCode: string;
    destinationUrl: string;
    trackablePath: string;
    clicks: number;
    appliedTag: boolean;
    preservedParams: string[];
  } | null>(null);
  const [showAddModal, setShowAddModal] = useState(false);
  const [editingProductId, setEditingProductId] = useState<string | null>(null);
  const [showCsvModal, setShowCsvModal] = useState(false);
  const [csvFeedback, setCsvFeedback] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [csvBusy, setCsvBusy] = useState(false);
  const [catalogBanner, setCatalogBanner] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [actionBusyId, setActionBusyId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  useEffect(() => {
    if (openAddTrigger && openAddTrigger > 0) {
      setShowAddModal(true);
    }
  }, [openAddTrigger]);

  // Media management modal state
  const [mediaProductId, setMediaProductId] = useState<string | null>(null);
  const [mediaFile, setMediaFile] = useState<File | null>(null);
  const [rightsStatus, setRightsStatus] = useState<MediaRightsStatus>('user_owned');
  const [mediaSource, setMediaSource] = useState('');
  const [licenseType, setLicenseType] = useState('');
  const [permissionEvidence, setPermissionEvidence] = useState('');
  const [allowModification, setAllowModification] = useState(true);
  const [setAsPrimary, setSetAsPrimary] = useState(true);
  const [mediaBusy, setMediaBusy] = useState(false);
  const [mediaFeedback, setMediaFeedback] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const liveProductsQuery = useQuery({
    queryKey: ['workspace-products', apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceProducts(apiBaseUrl!, liveWorkspaceId!),
    enabled: isLive,
  });

  // Never fall back to preview fixtures when authenticated in production mode.
  const activeProducts = isLive ? (liveProductsQuery.data ?? []) : products;
  const mediaProduct = activeProducts.find((p) => p.id === mediaProductId) ?? null;

  // Manual entry / edit form
  const [title, setTitle] = useState('');
  const [merchant, setMerchant] = useState('');
  const [networkSlug, setNetworkSlug] = useState('custom');
  const [price, setPrice] = useState('');
  const [origPrice, setOrigPrice] = useState('');
  const [cat, setCat] = useState<ProductCategory>('electronics');
  const [availability, setAvailability] = useState<Product['availability']>('in_stock');
  const [sourceUrl, setSourceUrl] = useState('');
  const [affiliateUrl, setAffiliateUrl] = useState('');
  const [description, setDescription] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [formBusy, setFormBusy] = useState(false);

  const filtered = useMemo(() => {
    let list = activeProducts.filter((p) => {
      if (mode === 'deals' && !p.offerExpiresAt && !(p.originalPrice && p.originalPriceVerified)) {
        return false;
      }
      if (category !== 'all' && p.category !== category) return false;
      if (statusFilter !== 'all' && p.status !== statusFilter) return false;
      if (query.trim()) {
        const q = query.toLowerCase();
        return p.title.toLowerCase().includes(q) || p.merchant.toLowerCase().includes(q);
      }
      return true;
    });
    if (sortBy === 'price_asc') list = [...list].sort((a, b) => a.currentPrice - b.currentPrice);
    if (sortBy === 'price_desc') list = [...list].sort((a, b) => b.currentPrice - a.currentPrice);
    if (sortBy === 'readiness') {
      list = [...list].sort(
        (a, b) => computeProductReadiness(b).score - computeProductReadiness(a).score
      );
    }
    return list;
  }, [activeProducts, mode, category, statusFilter, query, sortBy]);

  const detailProduct = activeProducts.find((p) => p.id === detailProductId) ?? null;

  const generateLinkMutation = useMutation({
    mutationFn: (product: Product) =>
      generateAffiliateLink(apiBaseUrl!, {
        workspace: liveWorkspaceId!,
        product: product.id,
        partner_tag: partnerTagInput.trim() || undefined,
      }),
    onSuccess: (res) => {
      setGeneratedLinkResult({
        shortCode: res.link.short_code,
        destinationUrl: res.link.destination_url,
        trackablePath: res.trackable_path,
        clicks: res.link.click_count_local,
        appliedTag: res.validation.applied_tag,
        preservedParams: res.validation.preserved_params,
      });
      onNotify?.(`Generated trackable affiliate link ${res.link.short_code}.`);
      queryClient.invalidateQueries({ queryKey: ['discovery-overview'] });
    },
    onError: (err: Error) => {
      setCatalogBanner({ kind: 'err', text: err.message });
    },
  });

  const handleBulkVerify = async () => {
    for (const id of selectedIds) {
      const p = activeProducts.find((x) => x.id === id);
      if (p) await handleVerifyAction(p);
    }
    setSelectedIds([]);
  };

  const handleBulkApprove = async () => {
    for (const id of selectedIds) {
      const p = activeProducts.find((x) => x.id === id);
      if (p) await handleApproveAction(p);
    }
    setSelectedIds([]);
  };

  const invalidateProductsCache = () => {
    queryClient.invalidateQueries({ queryKey: ['workspace-products', apiBaseUrl, liveWorkspaceId] });
    queryClient.invalidateQueries({ queryKey: ['workspace-products'] });
  };

  const syncUpdatedProduct = (updated: Product) => {
    invalidateProductsCache();
    onProductUpdated?.(updated);
  };

  const resetProductForm = () => {
    setEditingProductId(null);
    setTitle('');
    setMerchant('');
    setNetworkSlug('custom');
    setPrice('');
    setOrigPrice('');
    setCat('electronics');
    setAvailability('in_stock');
    setSourceUrl('');
    setAffiliateUrl('');
    setDescription('');
    setFormError(null);
  };

  const openAddModal = () => {
    resetProductForm();
    setShowAddModal(true);
  };

  const openEditModal = (product: Product) => {
    setEditingProductId(product.id);
    setTitle(product.title);
    setMerchant(product.merchant);
    setNetworkSlug(product.networkSlug || 'custom');
    setPrice(String(product.currentPrice));
    setOrigPrice(product.originalPrice != null ? String(product.originalPrice) : '');
    setCat(product.category);
    setAvailability(product.availability);
    setSourceUrl(product.sourceUrl);
    setAffiliateUrl(product.affiliateUrl);
    setDescription(product.description);
    setFormError(null);
    setShowAddModal(true);
  };

  const handleOpenMedia = (productId: string) => {
    setMediaProductId(productId);
    setMediaFile(null);
    setMediaFeedback(null);
    setMediaSource('');
    setLicenseType('');
    setPermissionEvidence('');
    setRightsStatus('user_owned');
    setAllowModification(true);
    setSetAsPrimary(true);
  };

  const handleUploadMedia = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mediaProduct) return;
    if (!isLive) {
      setMediaFeedback({
        kind: 'err',
        text: 'Sign in to a Django workspace in Integrations to upload permitted images to Cloudinary.',
      });
      return;
    }
    if (!mediaFile) {
      setMediaFeedback({ kind: 'err', text: 'Select a PNG, JPEG, or WEBP image file (max 10 MB).' });
      return;
    }
    if (
      ['authorized', 'licensed', 'user_owned'].includes(rightsStatus) &&
      !mediaSource.trim() &&
      !licenseType.trim() &&
      !permissionEvidence.trim()
    ) {
      setMediaFeedback({
        kind: 'err',
        text: 'Provide media source, license type, or permission evidence for authorized/licensed/user-owned media.',
      });
      return;
    }

    setMediaBusy(true);
    setMediaFeedback(null);
    try {
      const formData = new FormData();
      formData.append('file', mediaFile);
      formData.append('rights_status', rightsStatus);
      formData.append('media_source', mediaSource.trim());
      formData.append('license_type', licenseType.trim());
      formData.append('permission_evidence', permissionEvidence.trim());
      formData.append('allow_modification', String(allowModification));
      formData.append('is_primary', String(setAsPrimary));

      const res = await uploadProductMedia(apiBaseUrl!, mediaProduct.id, formData);
      syncUpdatedProduct(res.product);
      setMediaFile(null);
      setMediaSource('');
      setLicenseType('');
      setPermissionEvidence('');
      setMediaFeedback({
        kind: 'ok',
        text: 'Image verified, uploaded to Cloudinary, and recorded with rights metadata.',
      });
      onNotify?.(`Uploaded permitted media for ${mediaProduct.title}.`);
    } catch (err) {
      setMediaFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Unable to upload product media.',
      });
    } finally {
      setMediaBusy(false);
    }
  };

  const handleSetPrimary = async (mediaId: string) => {
    if (!mediaProduct || !apiBaseUrl) return;
    setMediaBusy(true);
    setMediaFeedback(null);
    try {
      const updated = await setPrimaryProductMedia(apiBaseUrl, mediaProduct.id, mediaId);
      syncUpdatedProduct(updated);
      setMediaFeedback({ kind: 'ok', text: 'Primary product image updated.' });
    } catch (err) {
      setMediaFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to update primary image.',
      });
    } finally {
      setMediaBusy(false);
    }
  };

  const handleDeleteMedia = async (mediaId: string) => {
    if (!mediaProduct || !apiBaseUrl) return;
    setMediaBusy(true);
    setMediaFeedback(null);
    try {
      const updated = await deleteProductMedia(apiBaseUrl, mediaProduct.id, mediaId);
      syncUpdatedProduct(updated);
      setMediaFeedback({ kind: 'ok', text: 'Media record removed from product.' });
    } catch (err) {
      setMediaFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to remove media record.',
      });
    } finally {
      setMediaBusy(false);
    }
  };

  const handleManualSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    const numericPrice = Number(price);
    if (!title.trim() || !merchant.trim() || !(numericPrice > 0)) {
      setFormError('Title, merchant, and a positive price are required.');
      return;
    }
    if (!isSafeHttpUrl(sourceUrl) || !isSafeHttpUrl(affiliateUrl)) {
      setFormError('Source URL and affiliate URL must use http:// or https://.');
      return;
    }
    const parsedOrig = origPrice.trim() ? Number(origPrice) : null;
    if (parsedOrig !== null && (Number.isNaN(parsedOrig) || parsedOrig < numericPrice)) {
      setFormError('Original price must be a valid number greater than or equal to the current price.');
      return;
    }

    if (isLive) {
      setFormBusy(true);
      setCatalogBanner(null);
      try {
        const payload = {
          workspace: liveWorkspaceId!,
          network_slug: networkSlug || 'custom',
          title: title.trim(),
          merchant: merchant.trim(),
          category: cat,
          description: description.trim() || '',
          current_price: numericPrice,
          original_price: parsedOrig,
          currency: 'INR',
          availability,
          source_url: sourceUrl.trim(),
          affiliate_url: affiliateUrl.trim(),
        };
        const saved = editingProductId
          ? await updateWorkspaceProduct(apiBaseUrl!, editingProductId, payload)
          : await createWorkspaceProduct(apiBaseUrl!, { ...payload, status: 'draft' });

        syncUpdatedProduct(saved);
        await liveProductsQuery.refetch();
        const msg = editingProductId
          ? `Updated "${saved.title}" in workspace catalog.`
          : `Saved "${saved.title}" as draft in workspace catalog.`;
        setCatalogBanner({ kind: 'ok', text: msg });
        onNotify?.(msg);
        resetProductForm();
        setShowAddModal(false);
      } catch (err) {
        // Keep the modal OPEN so the user can see and fix backend validation errors.
        const msg = err instanceof Error ? err.message : 'Unable to save product to Django API.';
        setFormError(msg);
      } finally {
        setFormBusy(false);
      }
      return;
    }

    // Preview Mode only (unauthenticated local session)
    const newProduct: Product = {
      id: editingProductId || `prod-${Date.now()}`,
      title: title.trim(),
      merchant: merchant.trim(),
      category: cat,
      description: description.trim() || 'Preview-only manual catalog entry.',
      currentPrice: numericPrice,
      originalPrice: parsedOrig ?? undefined,
      originalPriceVerified: false,
      currency: 'INR',
      availability,
      sourceUrl: sourceUrl.trim(),
      affiliateUrl: affiliateUrl.trim(),
      imageRights: 'unverified',
      networkSlug: networkSlug || 'custom',
      networkName: 'Manual Entry (Preview)',
      status: 'draft',
      favorite: false,
      merchantRestricted: false,
    };
    if (editingProductId) {
      onProductUpdated?.(newProduct);
    } else {
      onAddProduct(newProduct);
    }
    setCatalogBanner({
      kind: 'ok',
      text: `Saved "${newProduct.title}" in Preview Mode only. Sign in via Integrations to persist to Neon PostgreSQL.`,
    });
    resetProductForm();
    setShowAddModal(false);
  };

  const handleToggleFavoriteAction = async (product: Product) => {
    if (!isLive) {
      onToggleFavorite(product.id);
      return;
    }
    setActionBusyId(product.id);
    setCatalogBanner(null);
    try {
      const updated = await updateWorkspaceProduct(apiBaseUrl!, product.id, {
        is_favorite: !product.favorite,
      });
      syncUpdatedProduct(updated);
    } catch (err) {
      setCatalogBanner({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to update favorite status.',
      });
    } finally {
      setActionBusyId(null);
    }
  };

  const handleVerifyAction = async (product: Product) => {
    if (!isLive) {
      onVerifyProduct(product.id);
      return;
    }
    setActionBusyId(product.id);
    setCatalogBanner(null);
    try {
      const updated = await verifyWorkspaceProduct(apiBaseUrl!, product.id);
      syncUpdatedProduct(updated);
      setCatalogBanner({ kind: 'ok', text: `Verified "${updated.title}" timestamp recorded.` });
      onNotify?.('Product verification timestamp saved.');
    } catch (err) {
      setCatalogBanner({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to verify product.',
      });
    } finally {
      setActionBusyId(null);
    }
  };

  const handleApproveAction = async (product: Product) => {
    if (!isLive) {
      onApproveProduct(product.id);
      return;
    }
    setActionBusyId(product.id);
    setCatalogBanner(null);
    try {
      const updated = await approveWorkspaceProduct(apiBaseUrl!, product.id);
      syncUpdatedProduct(updated);
      setCatalogBanner({ kind: 'ok', text: `Approved "${updated.title}" for catalog and studio use.` });
      onNotify?.('Product approved.');
    } catch (err) {
      setCatalogBanner({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to approve product.',
      });
    } finally {
      setActionBusyId(null);
    }
  };

  const handleDeleteAction = async (product: Product) => {
    if (!isLive) return;
    setActionBusyId(product.id);
    setCatalogBanner(null);
    try {
      await deleteWorkspaceProduct(apiBaseUrl!, product.id);
      setConfirmDeleteId(null);
      invalidateProductsCache();
      setCatalogBanner({ kind: 'ok', text: `Deleted "${product.title}" from workspace catalog.` });
      onNotify?.('Product deleted.');
    } catch (err) {
      setCatalogBanner({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to delete product.',
      });
    } finally {
      setActionBusyId(null);
    }
  };

  const handleCsvUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setCsvFeedback(null);

    if (isLive) {
      setCsvBusy(true);
      try {
        const summary = await importWorkspaceProductsCsv(apiBaseUrl!, liveWorkspaceId!, file, 'custom');
        invalidateProductsCache();
        await liveProductsQuery.refetch();
        const dupCount = summary.duplicates_skipped ?? 0;
        setCsvFeedback({
          kind: 'ok',
          text: `CSV imported to workspace: created ${summary.created ?? 0}, updated ${summary.updated ?? 0}, duplicates skipped ${dupCount}, skipped ${summary.skipped ?? 0}.`,
        });
        onNotify?.('CSV products imported into Django catalog.');
      } catch (err) {
        setCsvFeedback({
          kind: 'err',
          text: err instanceof Error ? err.message : 'CSV import failed.',
        });
      } finally {
        setCsvBusy(false);
      }
      return;
    }

    const text = await file.text();
    const lines = text.split(/\r?\n/).filter((l) => l.trim());
    if (lines.length < 2) {
      setCsvFeedback({ kind: 'err', text: 'CSV must include a header row and at least one product row.' });
      return;
    }
    const headers = lines[0].split(',').map((h) => h.trim().toLowerCase());
    const required = ['title', 'merchant', 'current_price', 'source_url', 'affiliate_url'];
    const missing = required.filter((r) => !headers.includes(r));
    if (missing.length > 0) {
      setCsvFeedback({ kind: 'err', text: `Missing required columns: ${missing.join(', ')}` });
      return;
    }
    const added: Product[] = [];
    for (let i = 1; i < lines.length; i += 1) {
      const cols = lines[i].split(',').map((c) => c.trim());
      const row: Record<string, string> = {};
      headers.forEach((h, idx) => {
        row[h] = cols[idx] ?? '';
      });
      const val = Number(row.current_price);
      if (!row.title || !row.merchant || !(val > 0) || !isSafeHttpUrl(row.affiliate_url)) continue;
      added.push({
        id: `csv-${Date.now()}-${i}`,
        title: row.title,
        merchant: row.merchant,
        category: (row.category as ProductCategory) || 'other',
        description: row.description || 'Imported via CSV.',
        currentPrice: val,
        originalPriceVerified: false,
        currency: row.currency || 'INR',
        availability: 'in_stock',
        sourceUrl: isSafeHttpUrl(row.source_url) ? row.source_url : row.affiliate_url,
        affiliateUrl: row.affiliate_url,
        imageRights: 'unverified',
        networkSlug: 'custom',
        networkName: 'CSV Import (Preview)',
        status: 'draft',
        favorite: false,
        merchantRestricted: false,
      });
    }
    if (added.length > 0) {
      onBulkAddProducts(added);
      setCsvFeedback({
        kind: 'ok',
        text: `Imported ${added.length} preview draft product(s). Sign in via Integrations to persist to Neon.`,
      });
    } else {
      setCsvFeedback({ kind: 'err', text: 'No valid product rows found in the uploaded CSV.' });
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={mode === 'discovery' ? 'Product Discovery' : mode === 'deals' ? 'Deals & Offers' : 'Product Catalog'}
        subtitle="Only authorized feeds, official APIs, and user-provided entries. No scraping of protected catalogs."
        action={
          <div className="flex items-center gap-2.5 flex-wrap">
            {isLive && (
              <button
                onClick={() => liveProductsQuery.refetch()}
                disabled={liveProductsQuery.isFetching}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${liveProductsQuery.isFetching ? 'animate-spin' : ''}`} />
                Refresh
              </button>
            )}
            <button
              onClick={() => {
                setCsvFeedback(null);
                setShowCsvModal(true);
              }}
              className="inline-flex items-center gap-2 px-3.5 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
            >
              <Upload className="w-3.5 h-3.5" />
              Import CSV
            </button>
            <button
              onClick={openAddModal}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white whitespace-nowrap"
            >
              <Plus className="w-3.5 h-3.5" />
              Add Product
            </button>
          </div>
        }
      />

      {!isLive && (
        <div className="p-3.5 rounded-xl border border-amber-500/30 bg-amber-500/10 text-xs text-amber-800 dark:text-amber-300">
          Preview Mode is active — displaying local sample fixtures. Sign in to your Django workspace
          in Integrations to view and save real products to Neon PostgreSQL.
        </div>
      )}

      {catalogBanner && (
        <div
          className={`flex items-center justify-between gap-3 p-3.5 rounded-xl border text-xs font-medium ${
            catalogBanner.kind === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          }`}
        >
          <span>{catalogBanner.text}</span>
          <button onClick={() => setCatalogBanner(null)} className="p-0.5 opacity-75 hover:opacity-100">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {mode === 'discovery' && (
        <DiscoveryDashboardPanel
          apiBaseUrl={apiBaseUrl}
          liveWorkspaceId={liveWorkspaceId}
          products={activeProducts}
          selectedCategory={category}
          onSelectProduct={(id) => {
            setGeneratedLinkResult(null);
            setDetailProductId(id);
          }}
          onNavigate={onNavigate}
          onNotify={onNotify}
        />
      )}

      {/* Filter Toolbar */}
      <div className="flex flex-col md:flex-row gap-3 md:items-center justify-between">
        <div className="relative flex-1 max-w-sm">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search title or merchant"
            className="w-full pl-9 pr-3 py-2 text-sm rounded-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 focus:outline-none focus:ring-2 focus:ring-emerald-500"
          />
        </div>
        <div className="flex items-center gap-2.5 flex-wrap">
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-3 py-2 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 capitalize"
          >
            <option value="all">All statuses</option>
            <option value="draft">Draft</option>
            <option value="approved">Approved</option>
            <option value="paused">Paused</option>
            <option value="expired">Expired</option>
            <option value="unavailable">Unavailable</option>
          </select>
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="px-3 py-2 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 capitalize"
          >
            <option value="all">All categories</option>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c.replace('_', ' ')}
              </option>
            ))}
          </select>
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as 'recent' | 'price_asc' | 'price_desc' | 'readiness')}
            className="px-3 py-2 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800"
          >
            <option value="recent">Sort: Recent</option>
            <option value="readiness">Sort: Readiness Score</option>
            <option value="price_asc">Price: Low to High</option>
            <option value="price_desc">Price: High to Low</option>
          </select>
          <div className="flex items-center p-0.5 rounded-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800">
            <button
              onClick={() => setViewMode('grid')}
              aria-label="Grid view"
              className={`p-1.5 rounded ${viewMode === 'grid' ? 'bg-slate-100 dark:bg-slate-800 text-emerald-600 dark:text-emerald-400' : 'text-slate-400'}`}
            >
              <LayoutGrid className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={() => setViewMode('list')}
              aria-label="List view"
              className={`p-1.5 rounded ${viewMode === 'list' ? 'bg-slate-100 dark:bg-slate-800 text-emerald-600 dark:text-emerald-400' : 'text-slate-400'}`}
            >
              <List className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      {selectedIds.length > 0 && (
        <div className="flex items-center justify-between gap-3 px-4 py-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-xs">
          <span className="font-medium text-emerald-800 dark:text-emerald-300 tabular-nums">
            {selectedIds.length} product(s) selected
          </span>
          <div className="flex items-center gap-2">
            <button
              onClick={handleBulkVerify}
              className="px-2.5 py-1 rounded-md border border-emerald-500/40 font-semibold text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10"
            >
              Bulk Verify
            </button>
            <button
              onClick={handleBulkApprove}
              className="px-2.5 py-1 rounded-md bg-emerald-600 hover:bg-emerald-500 text-white font-semibold"
            >
              Bulk Approve
            </button>
            <button
              onClick={() => setSelectedIds([])}
              className="px-2 py-1 text-slate-600 dark:text-slate-400 hover:underline"
            >
              Clear
            </button>
          </div>
        </div>
      )}

      {/* Loading / Error / Empty states */}
      {isLive && liveProductsQuery.isLoading ? (
        <div className="p-10 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0C1527] text-center text-sm text-slate-500 dark:text-slate-400">
          Loading workspace products from Django API...
        </div>
      ) : isLive && liveProductsQuery.isError ? (
        <div className="p-8 rounded-xl border border-rose-500/30 bg-rose-500/10 text-center space-y-3">
          <p className="text-sm font-medium text-rose-700 dark:text-rose-300">
            {liveProductsQuery.error instanceof Error
              ? liveProductsQuery.error.message
              : 'Failed to load workspace products.'}
          </p>
          <button
            onClick={() => liveProductsQuery.refetch()}
            className="px-4 py-2 text-xs font-semibold rounded-lg bg-rose-600 text-white hover:bg-rose-500"
          >
            Retry loading products
          </button>
        </div>
      ) : filtered.length === 0 ? (
        <div className="p-10 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 bg-white dark:bg-[#0C1527] text-center space-y-3">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {activeProducts.length === 0
              ? isLive
                ? 'No products saved in this workspace yet'
                : 'No preview products available'
              : mode === 'deals'
                ? 'No verified deals match the current filters'
                : 'No products match your filters'}
          </h3>
          <p className="text-xs text-slate-500 dark:text-slate-400 max-w-md mx-auto">
            {activeProducts.length === 0
              ? 'Click Add Product to save a draft entry directly to your workspace database, or import a CSV catalog.'
              : 'Adjust the search, status, or category filters to view other items.'}
          </p>
          {activeProducts.length === 0 && (
            <button
              onClick={openAddModal}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white"
            >
              <Plus className="w-3.5 h-3.5" />
              Add First Product
            </button>
          )}
        </div>
      ) : viewMode === 'list' ? (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-slate-500 dark:text-slate-400 border-b border-slate-200/90 dark:border-slate-800/80">
                <tr>
                  <th className="px-4 py-3 text-left w-8">
                    <input
                      type="checkbox"
                      aria-label="Select all visible products"
                      checked={selectedIds.length === filtered.length && filtered.length > 0}
                      onChange={(e) =>
                        setSelectedIds(e.target.checked ? filtered.map((p) => p.id) : [])
                      }
                      className="accent-emerald-600"
                    />
                  </th>
                  <th className="px-3 py-3 text-left font-medium">Product</th>
                  <th className="px-3 py-3 text-left font-medium">Status</th>
                  <th className="px-3 py-3 text-left font-medium">Readiness</th>
                  <th className="px-3 py-3 text-right font-medium">Price</th>
                  <th className="px-5 py-3 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                {filtered.map((product) => {
                  const readiness = computeProductReadiness(product);
                  const checked = selectedIds.includes(product.id);
                  return (
                    <tr key={product.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/30">
                      <td className="px-4 py-3">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) =>
                            setSelectedIds((prev) =>
                              e.target.checked
                                ? [...prev, product.id]
                                : prev.filter((id) => id !== product.id)
                            )
                          }
                          className="accent-emerald-600"
                        />
                      </td>
                      <td className="px-3 py-3">
                        <button
                          onClick={() => {
                            setGeneratedLinkResult(null);
                            setDetailProductId(product.id);
                          }}
                          className="flex items-center gap-3 text-left min-w-[200px]"
                        >
                          <SafeImage
                            src={
                              ['authorized', 'licensed', 'user_owned'].includes(product.imageRights)
                                ? product.imageUrl
                                : undefined
                            }
                            alt={product.title}
                            fallbackLabel="Text"
                            className="w-9 h-9 rounded-lg object-cover border border-slate-200 dark:border-slate-800 shrink-0"
                          />
                          <div className="min-w-0">
                            <p className="font-semibold text-slate-900 dark:text-slate-100 truncate max-w-[240px]">
                              {product.title}
                            </p>
                            <p className="text-[11px] text-slate-500 truncate">
                              {product.merchant} · {product.category.replace('_', ' ')}
                            </p>
                          </div>
                        </button>
                      </td>
                      <td className="px-3 py-3 capitalize font-medium text-slate-600 dark:text-slate-300">
                        {product.status}
                      </td>
                      <td className="px-3 py-3">
                        <ReadinessMeter score={readiness.score} compact />
                      </td>
                      <td className="px-3 py-3 text-right font-mono tabular-nums text-emerald-600 dark:text-emerald-400 whitespace-nowrap">
                        {getPublicPriceLabel(product)}
                      </td>
                      <td className="px-5 py-3 text-right space-x-2 whitespace-nowrap">
                        <button
                          onClick={() => {
                            setGeneratedLinkResult(null);
                            setDetailProductId(product.id);
                          }}
                          className="text-emerald-600 dark:text-emerald-400 font-medium hover:underline"
                        >
                          Inspect
                        </button>
                        <button
                          onClick={() => openEditModal(product)}
                          className="text-slate-500 hover:text-slate-900 dark:hover:text-slate-100"
                        >
                          Edit
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        /* Product Grid */
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-5">
          {filtered.map((product) => {
            const rightsOk = ['authorized', 'licensed', 'user_owned'].includes(product.imageRights);
            const priceRestricted = isProductPriceRestricted(product);
            const busy = actionBusyId === product.id;
            const readiness = computeProductReadiness(product);
            const expiresHours = product.offerExpiresAt
              ? Math.max(0, Math.round((new Date(product.offerExpiresAt).getTime() - Date.now()) / 36e5))
              : null;
            return (
              <div
                key={product.id}
                className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden flex flex-col hover:border-slate-300 dark:hover:border-slate-700 transition-colors"
              >
                <div
                  onClick={() => {
                    setGeneratedLinkResult(null);
                    setDetailProductId(product.id);
                  }}
                  className="cursor-pointer"
                >
                  <SafeImage
                    src={rightsOk ? product.imageUrl : undefined}
                    alt={product.title}
                    fallbackLabel={rightsOk ? product.title : 'Text-only mode (rights unverified)'}
                    className="w-full h-44 object-cover"
                  />
                </div>
                <div className="p-5 flex-1 flex flex-col gap-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="text-xs text-slate-500 dark:text-slate-400">
                      {product.merchant} · {product.networkName}
                      {expiresHours !== null && expiresHours <= 72 && (
                        <span className="ml-1.5 inline-flex items-center gap-0.5 text-amber-600 dark:text-amber-400 font-mono">
                          <Clock className="w-3 h-3" />
                          {expiresHours}h left
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        onClick={() => handleToggleFavoriteAction(product)}
                        disabled={busy}
                        aria-label={product.favorite ? 'Remove favorite' : 'Mark favorite'}
                        className={`p-1 rounded hover:bg-slate-100 dark:hover:bg-slate-800 ${
                          product.favorite ? 'text-amber-500' : 'text-slate-400'
                        }`}
                      >
                        <Star className="w-4 h-4" fill={product.favorite ? 'currentColor' : 'none'} />
                      </button>
                      <button
                        onClick={() => openEditModal(product)}
                        disabled={busy}
                        aria-label="Edit product"
                        className="p-1 rounded text-slate-400 hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      {isLive && (
                        <button
                          onClick={() => setConfirmDeleteId(confirmDeleteId === product.id ? null : product.id)}
                          disabled={busy}
                          aria-label="Delete product"
                          className="p-1 rounded text-slate-400 hover:text-rose-500 hover:bg-rose-500/10"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  </div>

                  <button
                    onClick={() => {
                      setGeneratedLinkResult(null);
                      setDetailProductId(product.id);
                    }}
                    className="text-left space-y-1.5 flex-1"
                  >
                    <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100 leading-snug hover:text-emerald-600 dark:hover:text-emerald-400 transition-colors">
                      {product.title}
                    </h3>
                    <p className="text-xs text-slate-600 dark:text-slate-400 line-clamp-2">
                      {product.description || 'No specifications recorded yet.'}
                    </p>
                  </button>

                  <ReadinessMeter score={readiness.score} />

                  <div className="flex items-baseline gap-2.5 pt-2 border-t border-slate-200 dark:border-slate-800/80">
                    <span
                      className={`text-lg font-semibold tabular-nums ${
                        priceRestricted
                          ? 'text-amber-600 dark:text-amber-400 text-sm'
                          : 'font-mono text-emerald-600 dark:text-emerald-400'
                      }`}
                    >
                      {priceRestricted
                        ? getPublicPriceLabel(product)
                        : formatCurrency(product.currentPrice, product.currency)}
                    </span>
                    {!priceRestricted && product.originalPrice && product.originalPriceVerified && (
                      <span className="text-xs font-mono tabular-nums text-slate-400 line-through">
                        {formatCurrency(product.originalPrice, product.currency)}
                      </span>
                    )}
                  </div>

                  <div className="text-xs text-slate-500 dark:text-slate-400">
                    Status:{' '}
                    <span
                      className={`capitalize font-medium ${
                        product.status === 'approved'
                          ? 'text-emerald-600 dark:text-emerald-400'
                          : product.status === 'draft'
                            ? 'text-amber-600 dark:text-amber-400'
                            : 'text-slate-800 dark:text-slate-200'
                      }`}
                    >
                      {product.status}
                    </span>
                    {' · '}
                    Media: <span className="capitalize">{product.imageRights.replace('_', ' ')}</span>
                  </div>

                  {confirmDeleteId === product.id && isLive ? (
                    <div className="flex items-center justify-between gap-2 p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/30 text-xs">
                      <span className="text-rose-700 dark:text-rose-300 font-medium">Delete permanently?</span>
                      <div className="flex items-center gap-1.5">
                        <button
                          onClick={() => setConfirmDeleteId(null)}
                          className="px-2 py-1 rounded border border-slate-300 dark:border-slate-700 text-[11px]"
                        >
                          Cancel
                        </button>
                        <button
                          onClick={() => handleDeleteAction(product)}
                          disabled={busy}
                          className="px-2.5 py-1 rounded bg-rose-600 text-white text-[11px] font-semibold disabled:opacity-50"
                        >
                          {busy ? 'Deleting...' : 'Confirm'}
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center gap-2 pt-1 flex-wrap">
                      <button
                        onClick={() => handleOpenMedia(product.id)}
                        className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
                      >
                        <ImagePlus className="w-3.5 h-3.5" />
                        Media
                      </button>
                      <button
                        onClick={() => handleVerifyAction(product)}
                        disabled={busy}
                        className="flex-1 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap disabled:opacity-50"
                      >
                        Verify price
                      </button>
                      {product.status !== 'approved' && (
                        <button
                          onClick={() => handleApproveAction(product)}
                          disabled={busy}
                          className="flex-1 inline-flex items-center justify-center gap-1 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white whitespace-nowrap disabled:opacity-50"
                        >
                          <Check className="w-3.5 h-3.5" />
                          Approve
                        </button>
                      )}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Product Media Management Modal */}
      {mediaProduct && (
        <div className="fixed inset-0 z-50 bg-black/65 flex items-center justify-center p-4">
          <div className="w-full max-w-2xl bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 max-h-[90vh] overflow-y-auto space-y-5">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">
                  Manage product media
                </h2>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5 line-clamp-1">
                  {mediaProduct.title}
                </p>
              </div>
              <button
                onClick={() => setMediaProductId(null)}
                className="p-1 text-slate-400 hover:text-slate-200"
                aria-label="Close media manager"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="flex items-start gap-2.5 p-3.5 rounded-lg border border-amber-500/30 bg-amber-500/10 text-xs text-amber-800 dark:text-amber-300">
              <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5" />
              <p>
                Upload only user-owned, licensed, or explicitly authorized product images. Do not
                upload scraped Amazon images. When authorized media is unavailable, the studio
                renders an honest text-only layout automatically.
              </p>
            </div>

            {/* Existing media items */}
            <div className="space-y-2.5">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Attached media ({mediaProduct.mediaItems?.length ?? (mediaProduct.imageUrl ? 1 : 0)})
              </h3>
              {mediaProduct.mediaItems && mediaProduct.mediaItems.length > 0 ? (
                <div className="space-y-2.5">
                  {mediaProduct.mediaItems.map((item) => (
                    <div
                      key={item.id}
                      className="flex flex-col sm:flex-row sm:items-center gap-3 p-3 rounded-xl bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800"
                    >
                      <SafeImage
                        src={item.image_url}
                        alt={mediaProduct.title}
                        fallbackLabel="Unavailable"
                        className="w-20 h-16 rounded-lg object-cover shrink-0 border border-slate-200 dark:border-slate-700"
                      />
                      <div className="flex-1 min-w-0 space-y-1 text-xs">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-semibold capitalize text-slate-900 dark:text-slate-100">
                            {item.rights_status.replace('_', ' ')}
                          </span>
                          {item.is_primary && (
                            <span className="text-emerald-600 dark:text-emerald-400 font-medium">
                              Primary
                            </span>
                          )}
                          <span className="text-slate-500 dark:text-slate-400">
                            {item.can_use_in_render ? 'Eligible for render' : 'Text-only fallback'}
                          </span>
                        </div>
                        <p className="text-[11px] text-slate-500 dark:text-slate-400 break-words">
                          {item.rights_source || 'No source/license note recorded'}
                        </p>
                      </div>
                      {liveWorkspaceId && (
                        <div className="flex items-center gap-2 shrink-0">
                          {!item.is_primary && (
                            <button
                              type="button"
                              disabled={mediaBusy}
                              onClick={() => handleSetPrimary(item.id)}
                              className="px-2.5 py-1.5 text-[11px] font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
                            >
                              Set primary
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={mediaBusy}
                            onClick={() => handleDeleteMedia(item.id)}
                            aria-label="Delete media item"
                            className="p-1.5 rounded-lg text-rose-500 hover:bg-rose-500/10 disabled:opacity-50"
                          >
                            <Trash2 className="w-4 h-4" />
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <div className="p-4 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 text-xs text-slate-500 dark:text-slate-400">
                  No uploaded product media attached yet. Renders will use the honest text-only template unless workspace policy blocks rendering without media rights.
                </div>
              )}
            </div>

            {/* Upload form */}
            <form onSubmit={handleUploadMedia} className="space-y-3.5 pt-3 border-t border-slate-200 dark:border-slate-800 text-xs">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Upload permitted image to Cloudinary
              </h3>
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp"
                onChange={(e) => setMediaFile(e.target.files?.[0] ?? null)}
                className="block w-full text-xs text-slate-500 file:mr-4 file:py-2 file:px-4 file:rounded-lg file:border-0 file:bg-emerald-600 file:text-white file:text-xs file:font-semibold"
              />
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="space-y-1">
                  <span className="text-slate-500 dark:text-slate-400 block">Rights status</span>
                  <select
                    value={rightsStatus}
                    onChange={(e) => setRightsStatus(e.target.value as MediaRightsStatus)}
                    className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                  >
                    <option value="user_owned">User owned (original photo)</option>
                    <option value="authorized">Authorized (written permission)</option>
                    <option value="licensed">Licensed (commercial license)</option>
                    <option value="unverified">Unverified (text-only fallback)</option>
                    <option value="restricted">Restricted (do not render)</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="text-slate-500 dark:text-slate-400 block">License type</span>
                  <input
                    value={licenseType}
                    onChange={(e) => setLicenseType(e.target.value)}
                    placeholder="e.g. Original photo, Brand press kit"
                    className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                  />
                </label>
              </div>
              <label className="space-y-1 block">
                <span className="text-slate-500 dark:text-slate-400 block">Media source</span>
                <input
                  value={mediaSource}
                  onChange={(e) => setMediaSource(e.target.value)}
                  placeholder="Where the image came from (never Amazon scraped URLs)"
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </label>
              <label className="space-y-1 block">
                <span className="text-slate-500 dark:text-slate-400 block">Permission evidence</span>
                <textarea
                  rows={2}
                  value={permissionEvidence}
                  onChange={(e) => setPermissionEvidence(e.target.value)}
                  placeholder="Invoice ref, license link, brand email reference, or confirmation of self-shot photo"
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </label>
              <div className="flex items-center gap-5 flex-wrap">
                <label className="inline-flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={allowModification}
                    onChange={(e) => setAllowModification(e.target.checked)}
                    className="rounded border-slate-400"
                  />
                  <span>Allow cropping & overlay composition</span>
                </label>
                <label className="inline-flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={setAsPrimary}
                    onChange={(e) => setSetAsPrimary(e.target.checked)}
                    className="rounded border-slate-400"
                  />
                  <span>Set as primary product image</span>
                </label>
              </div>

              {mediaFeedback && (
                <p
                  className={
                    mediaFeedback.kind === 'ok'
                      ? 'text-emerald-600 dark:text-emerald-400 font-medium'
                      : 'text-rose-500 font-medium'
                  }
                >
                  {mediaFeedback.text}
                </p>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setMediaProductId(null)}
                  className="px-4 py-2 text-xs rounded-lg border border-slate-300 dark:border-slate-700"
                >
                  Close
                </button>
                <button
                  type="submit"
                  disabled={mediaBusy || !liveWorkspaceId}
                  className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                >
                  <Upload className="w-3.5 h-3.5" />
                  {mediaBusy ? 'Uploading...' : 'Upload to Cloudinary'}
                </button>
              </div>
              {!liveWorkspaceId && (
                <p className="text-[11px] text-amber-600 dark:text-amber-400">
                  Preview Mode is active. Sign in via Integrations to upload real product media to your Django workspace and Cloudinary.
                </p>
              )}
            </form>
          </div>
        </div>
      )}

      {/* Manual Add / Edit Product Modal */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="w-full max-w-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between mb-4">
              <div>
                <h2 className="text-lg font-semibold">
                  {editingProductId ? 'Edit product' : 'Add affiliate product manually'}
                </h2>
                <p className="text-[11px] text-slate-500 dark:text-slate-400">
                  {isLive
                    ? 'Saves directly to your authenticated Django workspace in Neon PostgreSQL.'
                    : 'Preview Mode only — sign in via Integrations to persist products.'}
                </p>
              </div>
              <button
                type="button"
                disabled={formBusy}
                onClick={() => {
                  setShowAddModal(false);
                  resetProductForm();
                }}
                className="p-1 text-slate-400 hover:text-slate-200 disabled:opacity-50"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <form onSubmit={handleManualSubmit} className="space-y-3.5 text-sm">
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Product title"
                required
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
              <div className="grid grid-cols-2 gap-3">
                <input
                  value={merchant}
                  onChange={(e) => setMerchant(e.target.value)}
                  placeholder="Merchant name"
                  required
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
                <select
                  value={cat}
                  onChange={(e) => setCat(e.target.value as ProductCategory)}
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 capitalize"
                >
                  {CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {c.replace('_', ' ')}
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <select
                  value={networkSlug}
                  onChange={(e) => setNetworkSlug(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="custom">Manual Entry</option>
                  <option value="amazon">Amazon Associates</option>
                  <option value="flipkart">Flipkart Affiliate</option>
                  <option value="cuelinks">Cuelinks</option>
                  <option value="vcommission">vCommission</option>
                  <option value="earnkart">EarnKaro</option>
                </select>
                <select
                  value={availability}
                  onChange={(e) => setAvailability(e.target.value as Product['availability'])}
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="in_stock">In stock</option>
                  <option value="low_stock">Low stock</option>
                  <option value="out_of_stock">Out of stock</option>
                  <option value="unknown">Unknown</option>
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={price}
                  onChange={(e) => setPrice(e.target.value)}
                  placeholder="Current price (INR)"
                  required
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={origPrice}
                  onChange={(e) => setOrigPrice(e.target.value)}
                  placeholder="Original price (optional)"
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </div>
              <input
                value={sourceUrl}
                onChange={(e) => setSourceUrl(e.target.value)}
                placeholder="Source URL (https://...)"
                required
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
              <input
                value={affiliateUrl}
                onChange={(e) => setAffiliateUrl(e.target.value)}
                placeholder="Approved affiliate URL (https://...)"
                required
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
              <textarea
                rows={3}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Verified product specifications and details"
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
              {formError && (
                <div className="p-3 rounded-lg border border-rose-500/30 bg-rose-500/10 text-xs text-rose-600 dark:text-rose-300 font-medium break-words">
                  {formError}
                </div>
              )}
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  disabled={formBusy}
                  onClick={() => {
                    setShowAddModal(false);
                    resetProductForm();
                  }}
                  className="px-4 py-2 text-xs rounded-lg border border-slate-300 dark:border-slate-700 disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={formBusy}
                  className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  {formBusy
                    ? 'Saving...'
                    : editingProductId
                      ? 'Save Changes'
                      : 'Save as Draft'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* CSV Import Modal */}
      {showCsvModal && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="w-full max-w-md bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold">Import catalog CSV</h2>
              <button onClick={() => setShowCsvModal(false)} className="p-1 text-slate-400 hover:text-slate-200">
                <X className="w-5 h-5" />
              </button>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Required columns: <code className="font-mono">title, merchant, current_price, source_url, affiliate_url</code>
            </p>
            <input
              type="file"
              accept=".csv"
              disabled={csvBusy}
              onChange={handleCsvUpload}
              className="block w-full text-xs text-slate-500 file:mr-4 file:py-2 file:px-4 file:rounded-lg file:border-0 file:bg-emerald-600 file:text-white file:text-xs file:font-semibold"
            />
            {csvBusy && <p className="text-xs text-slate-500">Uploading CSV to Django workspace...</p>}
            {csvFeedback && (
              <p
                className={`text-xs font-medium ${
                  csvFeedback.kind === 'ok'
                    ? 'text-emerald-600 dark:text-emerald-400'
                    : 'text-rose-500'
                }`}
              >
                {csvFeedback.text}
              </p>
            )}
          </div>
        </div>
      )}
      {/* Product Detail Drawer with Readiness Checklist & Affiliate Link Generator */}
      <Drawer
        open={Boolean(detailProduct)}
        onClose={() => setDetailProductId(null)}
        title={detailProduct?.title || 'Product Details'}
        subtitle={
          detailProduct
            ? `${detailProduct.merchant} · ${detailProduct.category.replace('_', ' ')} · ${detailProduct.status}`
            : undefined
        }
        footer={
          detailProduct && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                {onNavigate && (
                  <>
                    <button
                      onClick={() => {
                        setDetailProductId(null);
                        onNavigate('content');
                      }}
                      className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      <Sparkles className="w-3.5 h-3.5 text-purple-500" />
                      Content Studio
                    </button>
                    <button
                      onClick={() => {
                        setDetailProductId(null);
                        onNavigate('media');
                      }}
                      className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      <Video className="w-3.5 h-3.5 text-violet-500" />
                      Reel Studio
                    </button>
                  </>
                )}
              </div>
              <div className="flex items-center gap-2">
                {!isLive && onDeleteProduct && (
                  <button
                    onClick={() => {
                      onDeleteProduct(detailProduct.id);
                      setDetailProductId(null);
                    }}
                    className="px-3 py-1.5 text-xs text-rose-500 hover:underline"
                  >
                    Remove
                  </button>
                )}
                <button
                  onClick={() => handleVerifyAction(detailProduct)}
                  className="px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700"
                >
                  Verify
                </button>
                <button
                  onClick={() => handleApproveAction(detailProduct)}
                  className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white"
                >
                  Approve
                </button>
              </div>
            </div>
          )
        }
      >
        {detailProduct && (() => {
          const readiness = computeProductReadiness(detailProduct);
          return (
            <div className="space-y-5 text-xs">
              <SafeImage
                src={
                  ['authorized', 'licensed', 'user_owned'].includes(detailProduct.imageRights)
                    ? detailProduct.imageUrl
                    : undefined
                }
                alt={detailProduct.title}
                fallbackLabel="No authorized product image — text-only template enabled"
                className="w-full h-52 object-cover rounded-xl border border-slate-200 dark:border-slate-800"
              />

              <div className="flex items-center justify-between gap-3">
                <div>
                  <span className="text-[11px] text-slate-500 block">Display price</span>
                  <span className="text-lg font-bold font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                    {getPublicPriceLabel(detailProduct)}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => {
                      setDetailProductId(null);
                      handleOpenMedia(detailProduct.id);
                    }}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    <ImagePlus className="w-3.5 h-3.5" />
                    Manage Media
                  </button>
                  <button
                    onClick={() => {
                      setDetailProductId(null);
                      openEditModal(detailProduct);
                    }}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    Edit
                  </button>
                </div>
              </div>

              <div className="space-y-1">
                <h4 className="font-semibold text-slate-900 dark:text-slate-100">
                  Verified Specifications
                </h4>
                <p className="text-slate-600 dark:text-slate-400 leading-relaxed">
                  {detailProduct.description || 'No specifications entered yet.'}
                </p>
              </div>

              {/* Readiness Checklist */}
              <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-3">
                <div className="flex items-center justify-between">
                  <h4 className="font-semibold text-slate-900 dark:text-slate-100">
                    Product Readiness Checklist
                  </h4>
                  <span className="font-mono font-semibold text-emerald-600 dark:text-emerald-400 tabular-nums">
                    {readiness.score}% · {readiness.label}
                  </span>
                </div>
                <ReadinessMeter score={readiness.score} />
                <div className="space-y-1.5 pt-1">
                  {readiness.checks.map((chk) => (
                    <div key={chk.id} className="flex items-start gap-2">
                      {chk.passed ? (
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500 shrink-0 mt-0.5" />
                      ) : (
                        <Circle className="w-3.5 h-3.5 text-slate-400 shrink-0 mt-0.5" />
                      )}
                      <div>
                        <p className={chk.passed ? 'text-slate-800 dark:text-slate-200' : 'text-amber-700 dark:text-amber-300'}>
                          {chk.label}
                        </p>
                        {!chk.passed && (
                          <p className="text-[11px] text-slate-500 dark:text-slate-400">{chk.hint}</p>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Affiliate Link Management */}
              <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-3">
                <div className="flex items-center gap-2 font-semibold text-slate-900 dark:text-slate-100">
                  <Link2 className="w-4 h-4 text-blue-500" />
                  <span>Affiliate Link Management</span>
                </div>
                <div className="flex items-center gap-2">
                  <code className="flex-1 text-[11px] font-mono bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 rounded-lg px-2.5 py-1.5 truncate">
                    {detailProduct.affiliateUrl}
                  </code>
                  <button
                    onClick={() => {
                      navigator.clipboard?.writeText(detailProduct.affiliateUrl);
                      onNotify?.('Affiliate URL copied to clipboard.');
                    }}
                    className="p-1.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 shrink-0"
                    aria-label="Copy affiliate URL"
                  >
                    <Copy className="w-3.5 h-3.5" />
                  </button>
                </div>

                {isLive && (
                  <div className="space-y-2 pt-2 border-t border-slate-100 dark:border-slate-800/70">
                    <div className="flex gap-2">
                      <input
                        value={partnerTagInput}
                        onChange={(e) => setPartnerTagInput(e.target.value)}
                        placeholder="Optional workspace tracking ID override (e.g. mytag-21)"
                        className="flex-1 px-2.5 py-1.5 text-[11px] font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                      />
                      <button
                        onClick={() => generateLinkMutation.mutate(detailProduct)}
                        disabled={generateLinkMutation.isPending}
                        className="inline-flex items-center gap-1 px-3 py-1.5 text-[11px] font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50 whitespace-nowrap"
                      >
                        {generateLinkMutation.isPending && <Loader2 className="w-3 h-3 animate-spin" />}
                        Generate Link
                      </button>
                    </div>
                    {generatedLinkResult && (
                      <div className="p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-500/30 space-y-1 text-[11px]">
                        <p className="font-semibold text-emerald-700 dark:text-emerald-300">
                          Trackable link ready · {generatedLinkResult.clicks} recorded click(s)
                        </p>
                        <p className="font-mono break-all text-slate-700 dark:text-slate-200">
                          {generatedLinkResult.trackablePath}
                        </p>
                        <p className="text-slate-600 dark:text-slate-400">
                          {generatedLinkResult.appliedTag
                            ? 'Workspace tracking tag applied without clobbering existing parameters.'
                            : 'Existing URL tracking parameters preserved.'}
                        </p>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          );
        })()}
      </Drawer>
    </div>
  );
}

interface NetworksViewProps {
  networks: AffiliateNetworkAccount[];
  onTestNetwork: (id: string) => Promise<void> | void;
  onSaveTag: (id: string, partnerTag: string) => Promise<void> | void;
  onFetchCuelinksCampaigns?: (
    netId: string,
    opts?: { q?: string; eligibleOnly?: boolean }
  ) => Promise<CuelinksCampaignsResponse>;
}

const NETWORK_DETAIL_LABELS: Record<string, string> = {
  connected: 'Connected',
  missing_api_key: 'Missing API key',
  invalid_credentials: 'Invalid credentials',
  insufficient_permissions: 'Insufficient permissions',
  free_operation_available: 'Free operation available',
  paid_operation_blocked: 'Paid operation blocked',
  pricing_unverified: 'Pricing unverified',
  product_feed_unavailable: 'Product feed unavailable',
  campaign_approval_required: 'Campaign approval required',
  no_eligible_campaign: 'No eligible campaign',
  deeplink_not_supported: 'Deep link not supported',
  channel_unverified: 'Channel unverified',
  malformed_response: 'Malformed API response',
  rate_limit_exceeded: 'Rate limit exceeded',
  unsupported_api_version: 'Unsupported API version',
  connection_failure: 'Connection failure',
  disabled_by_default: 'Disabled by default',
  pending_verification: 'Pending verification',
  not_configured: 'Not configured',
  manual_only: 'Manual only',
};

export function AffiliateNetworksView({
  networks,
  onTestNetwork,
  onSaveTag,
  onFetchCuelinksCampaigns,
}: NetworksViewProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [tagInput, setTagInput] = useState('');
  const [tagError, setTagError] = useState('');
  const [testingId, setTestingId] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [campaignsOpenForId, setCampaignsOpenForId] = useState<string | null>(null);
  const [campaignQuery, setCampaignQuery] = useState('');
  const [eligibleOnly, setEligibleOnly] = useState(true);
  const [campaignsLoading, setCampaignsLoading] = useState(false);
  const [campaignsError, setCampaignsError] = useState('');
  const [campaignsList, setCampaignsList] = useState<CuelinksCampaign[]>([]);
  const [campaignsMeta, setCampaignsMeta] = useState<{
    total?: number;
    page?: number;
    totalPages?: number;
    httpStatus?: number | null;
    remaining?: number | null;
  } | null>(null);

  const loadCampaigns = async (
    netId: string,
    opts?: { q?: string; eligibleOnly?: boolean }
  ) => {
    if (!onFetchCuelinksCampaigns) return;
    setCampaignsOpenForId(netId);
    setCampaignsLoading(true);
    setCampaignsError('');
    try {
      const res = await onFetchCuelinksCampaigns(netId, {
        q: opts?.q ?? campaignQuery,
        eligibleOnly: opts?.eligibleOnly ?? eligibleOnly,
      });
      if (!res.ok) {
        setCampaignsList([]);
        setCampaignsMeta({
          httpStatus: res.http_status,
          remaining: res.rate_limit_remaining,
        });
        setCampaignsError(res.message || `Failed to load campaigns (${res.detail_status || 'error'}).`);
      } else {
        setCampaignsList(Array.isArray(res.campaigns) ? res.campaigns : []);
        setCampaignsMeta({
          total: res.meta?.total ?? res.campaign_count ?? res.campaigns.length,
          page: res.meta?.page ?? 1,
          totalPages: res.meta?.total_pages,
          httpStatus: res.http_status,
          remaining: res.rate_limit_remaining,
        });
      }
    } catch (err) {
      setCampaignsList([]);
      setCampaignsMeta(null);
      setCampaignsError(err instanceof Error ? err.message : 'Unable to fetch Cuelinks campaigns.');
    } finally {
      setCampaignsLoading(false);
    }
  };

  const monogramColor = (slug: string) => {
    if (slug.includes('amazon')) return 'bg-amber-500/15 text-amber-600 dark:text-amber-400';
    if (slug.includes('flipkart')) return 'bg-blue-500/15 text-blue-600 dark:text-blue-400';
    if (slug.includes('cuelinks')) return 'bg-violet-500/15 text-violet-600 dark:text-violet-400';
    if (slug.includes('earnkaro')) return 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400';
    return 'bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300';
  };

  const statusTone = (st: AffiliateNetworkAccount['status'], detail?: string) => {
    if (st === 'connected') return 'text-emerald-600 dark:text-emerald-400';
    if (
      st === 'error' ||
      detail === 'invalid_credentials' ||
      detail === 'insufficient_permissions' ||
      detail === 'paid_operation_blocked' ||
      detail === 'rate_limit_exceeded'
    ) {
      return 'text-rose-600 dark:text-rose-400';
    }
    if (
      st === 'pending_verification' ||
      st === 'disabled_by_default' ||
      detail === 'pricing_unverified' ||
      detail === 'campaign_approval_required'
    ) {
      return 'text-amber-600 dark:text-amber-400';
    }
    return 'text-slate-500 dark:text-slate-400';
  };

  const statusLabel = (net: AffiliateNetworkAccount) => {
    if (net.status === 'connected') return 'Connected';
    if (net.detailStatus && NETWORK_DETAIL_LABELS[net.detailStatus]) {
      return NETWORK_DETAIL_LABELS[net.detailStatus];
    }
    if (NETWORK_DETAIL_LABELS[net.status]) {
      return NETWORK_DETAIL_LABELS[net.status];
    }
    return net.status.replace(/_/g, ' ');
  };

  const validateTagForNetwork = (net: AffiliateNetworkAccount, rawTag: string): string => {
    const cleaned = rawTag.trim();
    if (!cleaned) return '';
    if (net.slug.startsWith('amazon') && /^\d+$/.test(cleaned)) {
      return 'Amazon store tags are alphanumeric (for example, yourtag-21), not numeric Cuelinks publisher IDs.';
    }
    if (net.slug === 'cuelinks' && cleaned.endsWith('-21')) {
      return 'Enter your numeric Cuelinks Publisher ID, not an Amazon Associates store tag.';
    }
    return '';
  };

  const handleSave = async (net: AffiliateNetworkAccount) => {
    const validationErr = validateTagForNetwork(net, tagInput);
    if (validationErr) {
      setTagError(validationErr);
      return;
    }
    setTagError('');
    setSavingId(net.id);
    try {
      await onSaveTag(net.id, tagInput.trim());
      setEditingId(null);
    } finally {
      setSavingId(null);
    }
  };

  const handleTest = async (netId: string) => {
    setTestingId(netId);
    try {
      await onTestNetwork(netId);
    } finally {
      setTestingId(null);
    }
  };

  const connectedCount = networks.filter((n) => n.status === 'connected').length;
  const apiReadyCount = networks.filter((n) => n.supportsApi).length;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Affiliate Networks"
        subtitle="Integration marketplace for authorized affiliate programs. Credentials remain Fernet-encrypted server-side and connections never simulate live status."
      />

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <StatCard label="Configured networks" value={networks.length} sub="Registered program adapters" />
        <StatCard label="Verified live connections" value={connectedCount} sub="Never simulated" tone="emerald" />
        <StatCard label="Official API support" value={apiReadyCount} sub="Others use CSV / manual import" tone="blue" />
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        {networks.map((net) => {
          const isTesting = testingId === net.id;
          const isSaving = savingId === net.id;
          const isFreeDocumented = net.pricingTier === 'free_documented' || net.freeOperationAvailable;
          const isUnverifiedPricing =
            net.isOptionalPaidIntegration && !isFreeDocumented && net.pricingTier !== 'paid';

          return (
            <div
              key={net.id}
              className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 flex flex-col justify-between gap-5"
            >
              <div className="space-y-4">
                <div className="flex items-start justify-between gap-4">
                  <div className="flex items-center gap-3.5 min-w-0">
                    <div className={`w-11 h-11 rounded-xl flex items-center justify-center font-bold text-sm shrink-0 ${monogramColor(net.slug)}`}>
                      {net.name.slice(0, 2).toUpperCase()}
                    </div>
                    <div className="min-w-0">
                      <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100 truncate">{net.name}</h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                        {net.region} · Rate limit {net.rateLimitPerMin}/min
                        {net.rateLimitRemaining != null ? ` · Remaining ${net.rateLimitRemaining}` : ''}
                      </p>
                    </div>
                  </div>
                  <span className={`text-xs font-medium whitespace-nowrap ${statusTone(net.status, net.detailStatus)}`}>
                    {isTesting ? 'Testing...' : statusLabel(net)}
                  </span>
                </div>

                <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">{net.note}</p>

                {(isFreeDocumented || isUnverifiedPricing || net.slug === 'cuelinks') && (
                  <div className="text-[11px] leading-relaxed space-y-1 text-slate-600 dark:text-slate-400">
                    {isFreeDocumented && (
                      <p className="text-emerald-700 dark:text-emerald-400 font-medium">
                        Free operation available — permitted in Strict Free Mode (₹0 budget).
                      </p>
                    )}
                    {isUnverifiedPricing && (
                      <p className="text-amber-700 dark:text-amber-400 font-medium">
                        Pricing unverified — blocked by default in Strict Free Mode (₹0 budget).
                      </p>
                    )}
                    {net.slug === 'cuelinks' && (
                      <p>
                        Product feed unavailable &amp; individual product images unavailable via Cuelinks API.
                        Campaigns, link conversion, offers, channels, and transactions are supported.
                      </p>
                    )}
                  </div>
                )}

                {net.lastError && net.status !== 'connected' && (
                  <p className="text-[11px] text-rose-600 dark:text-rose-400 leading-relaxed bg-rose-500/5 border border-rose-500/20 rounded-lg px-3 py-2">
                    {net.lastError}
                  </p>
                )}

                <div className="grid grid-cols-3 gap-2 pt-1 text-[11px]">
                  <div className="p-2.5 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                    <span className="block text-slate-400">API access</span>
                    <span className="font-medium text-slate-800 dark:text-slate-200">
                      {net.supportsApi ? 'Supported' : 'Manual only'}
                    </span>
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                    <span className="block text-slate-400">CSV import</span>
                    <span className="font-medium text-slate-800 dark:text-slate-200">
                      {net.supportsCsvImport ? 'Supported' : 'Unavailable'}
                    </span>
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                    <span className="block text-slate-400">Product feed</span>
                    <span className="font-medium text-slate-800 dark:text-slate-200">
                      {net.productFeedAvailable ? 'Available' : 'Unavailable'}
                    </span>
                  </div>
                </div>
              </div>

              {editingId === net.id ? (
                <div className="space-y-2 pt-3 border-t border-slate-200 dark:border-slate-800/80">
                  <div className="flex gap-2">
                    <input
                      value={tagInput}
                      onChange={(e) => {
                        setTagInput(e.target.value);
                        if (tagError) setTagError('');
                      }}
                      placeholder={
                        net.slug === 'cuelinks'
                          ? 'Cuelinks Publisher ID (numeric)'
                          : net.slug.startsWith('amazon')
                          ? 'Amazon Associates store tag (e.g. tag-21)'
                          : 'Workspace partner tag / tracking ID'
                      }
                      className="flex-1 px-3 py-2 text-xs font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                    />
                    <button
                      type="button"
                      disabled={isSaving}
                      onClick={() => handleSave(net)}
                      className="px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-60 text-white inline-flex items-center gap-1.5"
                    >
                      {isSaving && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      Save
                    </button>
                    <button
                      type="button"
                      disabled={isSaving}
                      onClick={() => {
                        setEditingId(null);
                        setTagError('');
                      }}
                      className="px-3 py-2 text-xs rounded-lg border border-slate-300 dark:border-slate-700"
                    >
                      Cancel
                    </button>
                  </div>
                  {tagError && (
                    <p className="text-[11px] text-rose-600 dark:text-rose-400">{tagError}</p>
                  )}
                </div>
              ) : (
                <div className="flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-slate-200 dark:border-slate-800/80">
                  <div className="text-xs text-slate-500 dark:text-slate-400">
                    <span className="font-mono">
                      {net.partnerTag ? `Tag: ${net.partnerTag}` : 'No tracking ID set'}
                    </span>
                    {net.lastVerifiedAt && (
                      <span className="block text-[11px] text-slate-400 mt-0.5">
                        Verified {new Date(net.lastVerifiedAt).toLocaleString('en-IN')}
                      </span>
                    )}
                    {!net.lastVerifiedAt && net.lastSyncedAt && (
                      <span className="block text-[11px] text-slate-400 mt-0.5">
                        Last synced {new Date(net.lastSyncedAt).toLocaleString('en-IN')}
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {net.slug === 'cuelinks' && onFetchCuelinksCampaigns && (
                      <button
                        type="button"
                        disabled={campaignsLoading && campaignsOpenForId === net.id}
                        onClick={() => {
                          if (campaignsOpenForId === net.id) {
                            setCampaignsOpenForId(null);
                          } else {
                            void loadCampaigns(net.id);
                          }
                        }}
                        className="px-3 py-1.5 text-xs font-medium rounded-lg border border-violet-300 dark:border-violet-700/70 text-violet-700 dark:text-violet-300 hover:bg-violet-500/10 disabled:opacity-60 inline-flex items-center gap-1.5"
                      >
                        {campaignsLoading && campaignsOpenForId === net.id ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Search className="w-3.5 h-3.5" />
                        )}
                        {campaignsOpenForId === net.id ? 'Hide Campaigns' : 'View Campaigns'}
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={isTesting || isSaving}
                      onClick={() => {
                        setEditingId(net.id);
                        setTagInput(net.partnerTag || '');
                        setTagError('');
                      }}
                      className="px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-60"
                    >
                      Configure Tag
                    </button>
                    <button
                      type="button"
                      disabled={isTesting || isSaving}
                      onClick={() => handleTest(net.id)}
                      className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 disabled:opacity-60 text-white inline-flex items-center gap-1.5"
                    >
                      {isTesting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      {isTesting ? 'Testing...' : 'Test Health'}
                    </button>
                  </div>
                </div>
              )}

              {net.slug === 'cuelinks' && campaignsOpenForId === net.id && (
                <div className="pt-3 border-t border-slate-200 dark:border-slate-800/80 space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      value={campaignQuery}
                      onChange={(e) => setCampaignQuery(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') void loadCampaigns(net.id, { q: campaignQuery });
                      }}
                      placeholder="Search campaigns (e.g. Agaro)"
                      className="flex-1 min-w-[160px] px-3 py-1.5 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                    />
                    <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-600 dark:text-slate-400 cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={eligibleOnly}
                        onChange={(e) => {
                          const next = e.target.checked;
                          setEligibleOnly(next);
                          void loadCampaigns(net.id, { eligibleOnly: next });
                        }}
                        className="rounded border-slate-300 dark:border-slate-700"
                      />
                      Eligible only
                    </label>
                    <button
                      type="button"
                      disabled={campaignsLoading}
                      onClick={() => void loadCampaigns(net.id, { q: campaignQuery, eligibleOnly })}
                      className="px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-60 inline-flex items-center gap-1"
                    >
                      <RefreshCw className={`w-3 h-3 ${campaignsLoading ? 'animate-spin' : ''}`} />
                      Refresh
                    </button>
                  </div>

                  {campaignsMeta && (
                    <p className="text-[11px] text-slate-500 dark:text-slate-400">
                      Showing {campaignsList.length} campaign(s)
                      {campaignsMeta.total != null ? ` of ${campaignsMeta.total}` : ''}
                      {campaignsMeta.httpStatus != null ? ` · HTTP ${campaignsMeta.httpStatus}` : ''}
                      {campaignsMeta.remaining != null ? ` · Rate limit remaining ${campaignsMeta.remaining}` : ''}
                    </p>
                  )}

                  {campaignsLoading ? (
                    <div className="flex items-center gap-2 text-xs text-slate-500 py-3">
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      Fetching live campaigns from Cuelinks API v3...
                    </div>
                  ) : campaignsError ? (
                    <p className="text-[11px] text-rose-600 dark:text-rose-400 bg-rose-500/5 border border-rose-500/20 rounded-lg px-3 py-2">
                      {campaignsError}
                    </p>
                  ) : campaignsList.length === 0 ? (
                    <p className="text-[11px] text-slate-500 dark:text-slate-400 bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 rounded-lg px-3 py-2.5">
                      No matching Cuelinks campaigns returned{campaignQuery.trim() ? ` for "${campaignQuery.trim()}"` : ''}.
                      Try toggling off "Eligible only" to inspect pending or unapproved campaigns.
                    </p>
                  ) : (
                    <div className="max-h-64 overflow-y-auto divide-y divide-slate-200 dark:divide-slate-800 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-[#060D1A]">
                      {campaignsList.map((camp, idx) => {
                        const statusVal = String(camp.access_status || camp.status || 'unknown').toLowerCase();
                        const deeplinkVal =
                          camp.deeplink ?? camp.deeplink_supported ?? camp.deep_link_allowed;
                        const payoutVal = camp.payout ?? camp.commission;
                        const siteVal = camp.website || camp.url || camp.domain || '';
                        return (
                          <div key={String(camp.id ?? idx)} className="px-3 py-2 text-[11px] flex items-start justify-between gap-3">
                            <div className="min-w-0">
                              <p className="font-semibold text-slate-900 dark:text-slate-100 truncate">
                                {camp.name || 'Unnamed campaign'}
                                {camp.id != null ? <span className="font-mono font-normal text-slate-400 ml-1.5">#{camp.id}</span> : null}
                              </p>
                              {siteVal && (
                                <p className="text-slate-500 dark:text-slate-400 truncate">{siteVal}</p>
                              )}
                            </div>
                            <div className="text-right shrink-0 space-y-0.5">
                              <span
                                className={`block font-medium ${
                                  statusVal === 'open' || statusVal === 'approved'
                                    ? 'text-emerald-600 dark:text-emerald-400'
                                    : 'text-amber-600 dark:text-amber-400'
                                }`}
                              >
                                {statusVal}
                              </span>
                              <span className="block text-slate-500 dark:text-slate-400">
                                {payoutVal != null && payoutVal !== '' ? `${payoutVal}` : 'Payout N/A'}
                                {deeplinkVal !== undefined ? ` · DL: ${deeplinkVal ? 'Yes' : 'No'}` : ''}
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
