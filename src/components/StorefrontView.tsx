import { useMemo, useState } from 'react';
import { ArrowLeft, ExternalLink, Search } from 'lucide-react';
import { Product, WorkspaceConfig } from '../types';
import { formatCurrency, getPublicPriceLabel, isProductPriceRestricted, isSafeHttpUrl } from '../lib/validators';
import { SafeImage } from './ui';

interface StorefrontViewProps {
  workspace: WorkspaceConfig;
  products: Product[];
  onBack: () => void;
  onOutboundClick: (product: Product) => void;
}

export function StorefrontView({ workspace, products, onBack, onOutboundClick }: StorefrontViewProps) {
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('all');

  const approved = useMemo(() => {
    return products.filter((p) => {
      if (p.status !== 'approved') return false;
      if (category !== 'all' && p.category !== category) return false;
      if (query.trim()) {
        const q = query.toLowerCase();
        return p.title.toLowerCase().includes(q) || p.merchant.toLowerCase().includes(q);
      }
      return true;
    });
  }, [products, query, category]);

  const categories = Array.from(new Set(products.filter((p) => p.status === 'approved').map((p) => p.category)));

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#060D1A] text-slate-900 dark:text-slate-100">
      <header className="sticky top-0 z-30 bg-white/90 dark:bg-[#091121]/90 backdrop-blur border-b border-slate-200 dark:border-slate-800/80">
        <div className="max-w-6xl mx-auto px-6 h-16 flex items-center justify-between gap-6">
          <div className="flex items-center gap-4 min-w-0">
            <span className="text-lg font-bold tracking-tight truncate">{workspace.brandKit.storeName}</span>
          </div>
          <div className="flex items-center gap-4 shrink-0">
            <button
              onClick={onBack}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back to App
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-6 py-10 space-y-8">
        <div className="space-y-2 max-w-2xl">
          <h1 className="text-3xl font-bold tracking-tight">{workspace.brandKit.storeName}</h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">{workspace.brandKit.tagline}</p>
          <p className="text-xs text-amber-700 dark:text-amber-400 pt-1">{workspace.disclosureEn}</p>
        </div>

        {/* Search & Category Filter */}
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
                onClick={() => setCategory(cat)}
                className={`px-3 py-1.5 text-xs font-medium rounded-md capitalize transition-colors ${
                  category === cat
                    ? 'bg-emerald-600 text-white'
                    : 'bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-300 hover:border-emerald-500/50'
                }`}
              >
                {cat.replace('_', ' ')}
              </button>
            ))}
          </div>
        </div>

        {/* Product Grid */}
        {approved.length === 0 ? (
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
                  className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden flex flex-col"
                >
                  <SafeImage
                    src={canShowImage ? product.imageUrl : undefined}
                    alt={product.title}
                    fallbackLabel={canShowImage ? product.title : 'Rights verification pending'}
                    className="w-full h-52 object-cover"
                  />
                  <div className="p-5 flex flex-col flex-1 gap-3">
                    <div className="text-xs text-slate-500 dark:text-slate-400">
                      <span>{product.merchant}</span>
                      <span aria-hidden="true"> · </span>
                      <span className="capitalize">{product.category.replace('_', ' ')}</span>
                    </div>
                    <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100 leading-snug">
                      {product.title}
                    </h2>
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
                    <a
                      href={safeUrl}
                      target="_blank"
                      rel="noopener noreferrer sponsored"
                      onClick={() => onOutboundClick(product)}
                      className="mt-1 inline-flex items-center justify-center gap-2 w-full py-2.5 px-4 text-sm font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white transition-colors"
                    >
                      View at {product.merchant}
                      <ExternalLink className="w-3.5 h-3.5" />
                    </a>
                  </div>
                </article>
              );
            })}
          </div>
        )}

        <footer className="pt-8 border-t border-slate-200 dark:border-slate-800/80 text-xs text-slate-500 dark:text-slate-400 space-y-1">
          <p className="font-tamil">{workspace.disclosureTa}</p>
          <p>
            Purchases are completed exclusively on authorized merchant websites. No payments or checkouts are collected here.
          </p>
        </footer>
      </main>
    </div>
  );
}
