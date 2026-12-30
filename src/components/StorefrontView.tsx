import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, ExternalLink, Search, ShieldCheck } from 'lucide-react';
import { Product, WorkspaceConfig } from '../types';
import { fetchDiscoveryOverview, fetchWorkspaceProducts, recordAffiliateClick } from '../lib/api';
import { formatCurrency, getPublicPriceLabel, isProductPriceRestricted, isSafeHttpUrl } from '../lib/validators';
import { Drawer, SafeImage } from './ui';

interface StorefrontViewProps {
  workspace: WorkspaceConfig;
  products: Product[];
  liveWorkspaceId?: string | null;
  onBack: () => void;
  onOutboundClick: (product: Product) => void;
}

export function StorefrontView({
  workspace,
  products,
  liveWorkspaceId,
  onBack,
  onOutboundClick,
}: StorefrontViewProps) {
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('all');
  const [selectedProduct, setSelectedProduct] = useState<Product | null>(null);
  const isLive = Boolean(liveWorkspaceId && workspace.apiBaseUrl);

  const liveProductsQuery = useQuery({
    queryKey: ['workspace-products', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceProducts(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveLinksQuery = useQuery({
    queryKey: ['discovery-overview', workspace.apiBaseUrl, liveWorkspaceId, 'all'],
    queryFn: () => fetchDiscoveryOverview(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const shortCodesByProduct = useMemo(() => {
    const map = new Map<string, string>();
    (liveLinksQuery.data?.scored_products ?? []).forEach((item) => {
      if (item.short_code) map.set(item.id, item.short_code);
    });
    return map;
  }, [liveLinksQuery.data]);

  const handleTrackOutboundClick = (product: Product) => {
    const shortCode = shortCodesByProduct.get(product.id);
    if (isLive && shortCode) {
      void recordAffiliateClick(workspace.apiBaseUrl, shortCode, 'storefront').catch(() => undefined);
    }
    onOutboundClick(product);
  };

  useEffect(() => {
    const prevTitle = document.title;
    document.title = `${workspace.brandKit.storeName} — Verified Affiliate Storefront`;
    return () => {
      document.title = prevTitle;
    };
  }, [workspace.brandKit.storeName]);

  const sourceProducts = isLive ? (liveProductsQuery.data ?? []) : products;
  const approvedAll = useMemo(
    () => sourceProducts.filter((p) => p.status === 'approved'),
    [sourceProducts]
  );

  const approved = useMemo(() => {
    return approvedAll.filter((p) => {
      if (category !== 'all' && p.category !== category) return false;
      if (query.trim()) {
        const q = query.toLowerCase();
        return (
          p.title.toLowerCase().includes(q) ||
          p.merchant.toLowerCase().includes(q) ||
          (p.description || '').toLowerCase().includes(q)
        );
      }
      return true;
    });
  }, [approvedAll, query, category]);

  const featured = useMemo(
    () => approvedAll.filter((p) => p.favorite).slice(0, 3),
    [approvedAll]
  );

  const categories = Array.from(new Set(approvedAll.map((p) => p.category)));

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#060D1A] text-slate-900 dark:text-slate-100">
      {/* Top Bar Contract: single wordmark, concise links, 1 back action */}
      <header className="sticky top-0 z-30 bg-white/90 dark:bg-[#091121]/90 backdrop-blur border-b border-slate-200 dark:border-slate-800/80">
        <div className="max-w-6xl mx-auto px-6 h-16 flex items-center justify-between gap-8">
          <span className="text-lg font-bold tracking-tight whitespace-nowrap shrink-0 truncate">
            {workspace.brandKit.storeName}
          </span>
          <nav className="hidden md:flex items-center gap-6 text-sm font-medium text-slate-600 dark:text-slate-300">
            <a href="#collections" className="hover:text-emerald-600 dark:hover:text-emerald-400 whitespace-nowrap shrink-0">
              Collections
            </a>
            <a href="#catalog" className="hover:text-emerald-600 dark:hover:text-emerald-400 whitespace-nowrap shrink-0">
              Catalog
            </a>
            <a href="#disclosure" className="hover:text-emerald-600 dark:hover:text-emerald-400 whitespace-nowrap shrink-0">
              Disclosure
            </a>
          </nav>
          <button
            onClick={onBack}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap shrink-0"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            Workspace
          </button>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-6 py-10 space-y-12">
        {/* Hero Section */}
        <section className="rounded-2xl bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 p-8 md:p-12 flex flex-col md:flex-row md:items-end justify-between gap-8">
          <div className="space-y-4 max-w-2xl">
            <p className="text-xs font-medium text-emerald-600 dark:text-emerald-400">
              Curated merchant picks · Verified links only
            </p>
            <h1 className="text-3xl md:text-5xl font-bold tracking-tight leading-tight" style={{ textWrap: 'balance' }}>
              {workspace.brandKit.storeName}
            </h1>
            <p className="text-sm md:text-base text-slate-600 dark:text-slate-400 leading-relaxed max-w-xl">
              {workspace.brandKit.tagline}
            </p>
            <p className="text-xs text-slate-500 dark:text-slate-400 flex items-start gap-2 pt-1">
              <ShieldCheck className="w-4 h-4 text-emerald-500 shrink-0 mt-0.5" />
              <span>{workspace.disclosureEn}</span>
            </p>
          </div>
          <div className="flex flex-col sm:flex-row md:flex-col gap-3 shrink-0 text-sm">
            <div className="px-4 py-3 rounded-xl bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800">
              <span className="block text-2xl font-bold font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                {approvedAll.length}
              </span>
              <span className="text-xs text-slate-500">Approved listings</span>
            </div>
            <div className="px-4 py-3 rounded-xl bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800">
              <span className="block text-2xl font-bold font-mono tabular-nums text-slate-900 dark:text-slate-100">
                {categories.length}
              </span>
              <span className="text-xs text-slate-500">Collections</span>
            </div>
          </div>
        </section>

        {/* Featured Picks (only shown when real favorited approved items exist) */}
        {featured.length > 0 && (
          <section id="collections" className="space-y-5">
            <h2 className="text-xl font-bold tracking-tight">Featured Picks</h2>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
              {featured.map((product) => {
                const canShowImage = ['authorized', 'licensed', 'user_owned'].includes(product.imageRights);
                return (
                  <button
                    key={product.id}
                    type="button"
                    onClick={() => setSelectedProduct(product)}
                    className="text-left bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden hover:-translate-y-0.5 transition-transform duration-150"
                  >
                    <SafeImage
                      src={canShowImage ? product.imageUrl : undefined}
                      alt={product.title}
                      fallbackLabel={product.title}
                      className="w-full h-44 object-cover"
                    />
                    <div className="p-4 space-y-1.5">
                      <p className="text-xs text-slate-500">{product.merchant} · {product.category.replace(/_/g, ' ')}</p>
                      <h3 className="text-sm font-semibold line-clamp-2">{product.title}</h3>
                      <p className="text-sm font-mono tabular-nums font-semibold text-emerald-600 dark:text-emerald-400">
                        {getPublicPriceLabel(product)}
                      </p>
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
        )}

        {/* Full Catalog Section */}
        <section id="catalog" className="space-y-6">
          <div className="flex flex-col md:flex-row gap-4 md:items-center justify-between">
            <div className="relative flex-1 max-w-md">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search verified products or merchants"
                className="w-full pl-9 pr-4 py-2 text-sm rounded-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 focus:outline-none focus:ring-2 focus:ring-emerald-500"
              />
            </div>
            <div className="flex flex-wrap gap-1.5">
              {['all', ...categories].map((cat) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setCategory(cat)}
                  className={`px-3 py-1.5 text-xs font-medium rounded-md capitalize transition-colors ${
                    category === cat
                      ? 'bg-emerald-600 text-white'
                      : 'bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-300 hover:border-emerald-500/50'
                  }`}
                >
                  {cat.replace(/_/g, ' ')}
                </button>
              ))}
            </div>
          </div>

          {isLive && liveProductsQuery.isLoading ? (
            <div className="py-16 text-center border border-dashed border-slate-300 dark:border-slate-800 rounded-xl text-sm text-slate-500">
              Loading approved storefront listings…
            </div>
          ) : isLive && liveProductsQuery.isError ? (
            <div className="py-16 text-center border border-rose-300/70 dark:border-rose-900/60 bg-rose-50/40 dark:bg-rose-950/20 rounded-xl text-sm text-rose-600 dark:text-rose-400">
              Unable to load live storefront products. Please try again.
            </div>
          ) : approved.length === 0 ? (
            <div className="py-16 text-center border border-dashed border-slate-300 dark:border-slate-800 rounded-xl text-sm text-slate-500">
              No approved storefront items match your filter.
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-6">
              {approved.map((product) => {
                const canShowImage = ['authorized', 'licensed', 'user_owned'].includes(product.imageRights);
                const safeUrl = isSafeHttpUrl(product.affiliateUrl) ? product.affiliateUrl : '#';
                return (
                  <article
                    key={product.id}
                    className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden flex flex-col hover:-translate-y-0.5 transition-transform duration-150"
                  >
                    <button
                      type="button"
                      onClick={() => setSelectedProduct(product)}
                      className="block w-full text-left"
                    >
                      <SafeImage
                        src={canShowImage ? product.imageUrl : undefined}
                        alt={product.title}
                        fallbackLabel={canShowImage ? product.title : 'Rights verification pending'}
                        className="w-full h-56 object-cover"
                      />
                    </button>
                    <div className="p-5 flex flex-col flex-1 gap-3">
                      <div className="text-xs text-slate-500 dark:text-slate-400">
                        <span>{product.merchant}</span>
                        <span aria-hidden="true"> · </span>
                        <span className="capitalize">{product.category.replace(/_/g, ' ')}</span>
                      </div>
                      <button
                        type="button"
                        onClick={() => setSelectedProduct(product)}
                        className="text-left text-base font-semibold text-slate-900 dark:text-slate-100 leading-snug hover:text-emerald-600 dark:hover:text-emerald-400"
                      >
                        {product.title}
                      </button>
                      <p className="text-xs text-slate-600 dark:text-slate-400 line-clamp-2 flex-1">
                        {product.description}
                      </p>
                      <div className="pt-2 border-t border-slate-200 dark:border-slate-800/80 flex items-baseline gap-2.5">
                        {isProductPriceRestricted(product) ? (
                          <span className="text-sm font-semibold text-amber-600 dark:text-amber-400">
                            {getPublicPriceLabel(product)}
                          </span>
                        ) : (
                          <>
                            <span className="text-lg font-semibold font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                              {formatCurrency(product.currentPrice, product.currency)}
                            </span>
                            {product.originalPrice && product.originalPriceVerified && (
                              <span className="text-xs font-mono tabular-nums text-slate-400 line-through">
                                {formatCurrency(product.originalPrice, product.currency)}
                              </span>
                            )}
                          </>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-500 dark:text-slate-400">
                        {product.verifiedAt ? `Verified ${new Date(product.verifiedAt).toLocaleDateString('en-IN')}` : 'Pending verification'}
                        {product.offerExpiresAt && (
                          <>
                            <span aria-hidden="true"> · </span>
                            <span>Ends {new Date(product.offerExpiresAt).toLocaleDateString('en-IN')}</span>
                          </>
                        )}
                      </div>
                      <div className="grid grid-cols-2 gap-2 pt-1">
                        <button
                          type="button"
                          onClick={() => setSelectedProduct(product)}
                          className="py-2 px-3 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                        >
                          Details
                        </button>
                        <a
                          href={safeUrl}
                          target="_blank"
                          rel="noopener noreferrer sponsored"
                          onClick={() => handleTrackOutboundClick(product)}
                          className="inline-flex items-center justify-center gap-1.5 py-2 px-3 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white transition-colors"
                        >
                          Visit Store
                          <ExternalLink className="w-3 h-3" />
                        </a>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <footer id="disclosure" className="pt-8 border-t border-slate-200 dark:border-slate-800/80 text-xs text-slate-500 dark:text-slate-400 space-y-2">
          <p className="font-tamil">{workspace.disclosureTa}</p>
          <p>
            Purchases are completed exclusively on authorized merchant websites. No payments or checkouts are collected here.
          </p>
        </footer>
      </main>

      {/* Product Detail Drawer */}
      <Drawer
        open={Boolean(selectedProduct)}
        onClose={() => setSelectedProduct(null)}
        title={selectedProduct?.title || 'Product details'}
        subtitle={selectedProduct ? `${selectedProduct.merchant} · ${selectedProduct.category.replace(/_/g, ' ')}` : undefined}
      >
        {selectedProduct && (() => {
          const canShow = ['authorized', 'licensed', 'user_owned'].includes(selectedProduct.imageRights);
          const safeUrl = isSafeHttpUrl(selectedProduct.affiliateUrl) ? selectedProduct.affiliateUrl : '#';
          return (
            <div className="space-y-5">
              <SafeImage
                src={canShow ? selectedProduct.imageUrl : undefined}
                alt={selectedProduct.title}
                fallbackLabel="Rights verification pending"
                className="w-full h-60 object-cover rounded-xl"
              />
              <div className="space-y-2">
                <p className="text-2xl font-bold font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                  {getPublicPriceLabel(selectedProduct)}
                </p>
                {selectedProduct.originalPrice && selectedProduct.originalPriceVerified && !isProductPriceRestricted(selectedProduct) && (
                  <p className="text-xs font-mono tabular-nums text-slate-400 line-through">
                    MRP {formatCurrency(selectedProduct.originalPrice, selectedProduct.currency)}
                  </p>
                )}
              </div>
              <div className="space-y-1.5 text-sm text-slate-600 dark:text-slate-300 leading-relaxed">
                <h3 className="text-xs font-semibold text-slate-500">Verified description</h3>
                <p>{selectedProduct.description || 'Details available on the official merchant page.'}</p>
              </div>
              <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 space-y-1 text-xs text-slate-500 dark:text-slate-400">
                <p>Availability: <span className="font-medium capitalize text-slate-800 dark:text-slate-200">{selectedProduct.availability.replace(/_/g, ' ')}</span></p>
                <p>Verified: <span className="font-medium text-slate-800 dark:text-slate-200">{selectedProduct.verifiedAt ? new Date(selectedProduct.verifiedAt).toLocaleString('en-IN') : 'Pending'}</span></p>
                <p className="pt-1">{workspace.disclosureEn}</p>
              </div>
              <a
                href={safeUrl}
                target="_blank"
                rel="noopener noreferrer sponsored"
                onClick={() => handleTrackOutboundClick(selectedProduct)}
                className="inline-flex items-center justify-center gap-2 w-full py-3 px-4 text-sm font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white transition-colors"
              >
                Continue to {selectedProduct.merchant}
                <ExternalLink className="w-4 h-4" />
              </a>
            </div>
          );
        })()}
      </Drawer>
    </div>
  );
}
