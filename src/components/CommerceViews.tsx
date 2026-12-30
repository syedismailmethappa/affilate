import { useMemo, useState } from 'react';
import { Check, Plus, Search, Star, Upload, X } from 'lucide-react';
import { AffiliateNetworkAccount, Product, ProductCategory } from '../types';
import { formatCurrency, isSafeHttpUrl } from '../lib/validators';
import { PageHeader, SafeImage } from './ui';

interface CatalogProps {
  mode: 'discovery' | 'catalog' | 'deals';
  products: Product[];
  onAddProduct: (product: Product) => void;
  onBulkAddProducts: (items: Product[]) => void;
  onToggleFavorite: (id: string) => void;
  onApproveProduct: (id: string) => void;
  onVerifyProduct: (id: string) => void;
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
  onAddProduct,
  onBulkAddProducts,
  onToggleFavorite,
  onApproveProduct,
  onVerifyProduct,
}: CatalogProps) {
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<string>('all');
  const [sortBy, setSortBy] = useState<'recent' | 'price_asc' | 'price_desc'>('recent');
  const [showAddModal, setShowAddModal] = useState(false);
  const [showCsvModal, setShowCsvModal] = useState(false);
  const [csvFeedback, setCsvFeedback] = useState<string | null>(null);

  // Manual entry form
  const [title, setTitle] = useState('');
  const [merchant, setMerchant] = useState('');
  const [price, setPrice] = useState('');
  const [origPrice, setOrigPrice] = useState('');
  const [cat, setCat] = useState<ProductCategory>('electronics');
  const [sourceUrl, setSourceUrl] = useState('');
  const [affiliateUrl, setAffiliateUrl] = useState('');
  const [description, setDescription] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const filtered = useMemo(() => {
    let list = products.filter((p) => {
      if (mode === 'deals' && !p.offerExpiresAt && !(p.originalPrice && p.originalPriceVerified)) {
        return false;
      }
      if (category !== 'all' && p.category !== category) return false;
      if (query.trim()) {
        const q = query.toLowerCase();
        return p.title.toLowerCase().includes(q) || p.merchant.toLowerCase().includes(q);
      }
      return true;
    });
    if (sortBy === 'price_asc') list = [...list].sort((a, b) => a.currentPrice - b.currentPrice);
    if (sortBy === 'price_desc') list = [...list].sort((a, b) => b.currentPrice - a.currentPrice);
    return list;
  }, [products, mode, category, query, sortBy]);

  const handleManualSubmit = (e: React.FormEvent) => {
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
    const parsedOrig = origPrice ? Number(origPrice) : undefined;
    const newProduct: Product = {
      id: `prod-${Date.now()}`,
      title: title.trim(),
      merchant: merchant.trim(),
      category: cat,
      description: description.trim() || 'User-provided verified catalog entry.',
      currentPrice: numericPrice,
      originalPrice: parsedOrig && parsedOrig >= numericPrice ? parsedOrig : undefined,
      originalPriceVerified: false,
      currency: 'INR',
      availability: 'in_stock',
      sourceUrl: sourceUrl.trim(),
      affiliateUrl: affiliateUrl.trim(),
      imageRights: 'unverified',
      networkSlug: 'custom',
      networkName: 'Manual Entry',
      status: 'draft',
      favorite: false,
      merchantRestricted: false,
    };
    onAddProduct(newProduct);
    setTitle('');
    setMerchant('');
    setPrice('');
    setOrigPrice('');
    setSourceUrl('');
    setAffiliateUrl('');
    setDescription('');
    setShowAddModal(false);
  };

  const handleCsvUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setCsvFeedback(null);
    const text = await file.text();
    const lines = text.split(/\r?\n/).filter((l) => l.trim());
    if (lines.length < 2) {
      setCsvFeedback('CSV must include a header row and at least one product row.');
      return;
    }
    const headers = lines[0].split(',').map((h) => h.trim().toLowerCase());
    const required = ['title', 'merchant', 'current_price', 'source_url', 'affiliate_url'];
    const missing = required.filter((r) => !headers.includes(r));
    if (missing.length > 0) {
      setCsvFeedback(`Missing required columns: ${missing.join(', ')}`);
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
        networkName: 'CSV Import',
        status: 'draft',
        favorite: false,
        merchantRestricted: false,
      });
    }
    if (added.length > 0) {
      onBulkAddProducts(added);
      setCsvFeedback(`Imported ${added.length} draft product(s). Review rights and verify prices before approving.`);
    } else {
      setCsvFeedback('No valid product rows found in the uploaded CSV.');
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title={mode === 'discovery' ? 'Product Discovery' : mode === 'deals' ? 'Deals & Offers' : 'Product Catalog'}
        subtitle="Only authorized feeds, official APIs, and user-provided entries. No scraping of protected catalogs."
        action={
          <div className="flex items-center gap-2.5">
            <button
              onClick={() => setShowCsvModal(true)}
              className="inline-flex items-center gap-2 px-3.5 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
            >
              <Upload className="w-3.5 h-3.5" />
              Import CSV
            </button>
            <button
              onClick={() => setShowAddModal(true)}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white whitespace-nowrap"
            >
              <Plus className="w-3.5 h-3.5" />
              Add Product
            </button>
          </div>
        }
      />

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
            onChange={(e) => setSortBy(e.target.value as 'recent' | 'price_asc' | 'price_desc')}
            className="px-3 py-2 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800"
          >
            <option value="recent">Sort: Recent</option>
            <option value="price_asc">Price: Low to High</option>
            <option value="price_desc">Price: High to Low</option>
          </select>
        </div>
      </div>

      {/* Product Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-5">
        {filtered.map((product) => {
          const rightsOk = ['authorized', 'licensed', 'user_owned'].includes(product.imageRights);
          return (
            <div
              key={product.id}
              className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden flex flex-col"
            >
              <SafeImage
                src={rightsOk ? product.imageUrl : undefined}
                alt={product.title}
                fallbackLabel={rightsOk ? product.title : 'Text-only mode (rights unverified)'}
                className="w-full h-44 object-cover"
              />
              <div className="p-5 flex-1 flex flex-col gap-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="text-xs text-slate-500 dark:text-slate-400">
                    {product.merchant} · {product.networkName}
                  </div>
                  <button
                    onClick={() => onToggleFavorite(product.id)}
                    aria-label={product.favorite ? 'Remove favorite' : 'Mark favorite'}
                    className={`p-1 rounded hover:bg-slate-100 dark:hover:bg-slate-800 ${
                      product.favorite ? 'text-amber-500' : 'text-slate-400'
                    }`}
                  >
                    <Star className="w-4 h-4" fill={product.favorite ? 'currentColor' : 'none'} />
                  </button>
                </div>

                <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100 leading-snug">
                  {product.title}
                </h3>
                <p className="text-xs text-slate-600 dark:text-slate-400 line-clamp-2 flex-1">{product.description}</p>

                <div className="flex items-baseline gap-2.5 pt-2 border-t border-slate-200 dark:border-slate-800/80">
                  <span className="text-lg font-semibold font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                    {formatCurrency(product.currentPrice, product.currency)}
                  </span>
                  {product.originalPrice && product.originalPriceVerified && (
                    <span className="text-xs font-mono tabular-nums text-slate-400 line-through">
                      {formatCurrency(product.originalPrice, product.currency)}
                    </span>
                  )}
                </div>

                <div className="text-xs text-slate-500 dark:text-slate-400">
                  Status: <span className="capitalize text-slate-800 dark:text-slate-200">{product.status}</span>
                  {' · '}
                  Media: <span className="capitalize">{product.imageRights.replace('_', ' ')}</span>
                </div>

                <div className="flex items-center gap-2 pt-1">
                  <button
                    onClick={() => onVerifyProduct(product.id)}
                    className="flex-1 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    Verify price
                  </button>
                  {product.status !== 'approved' && (
                    <button
                      onClick={() => onApproveProduct(product.id)}
                      className="flex-1 inline-flex items-center justify-center gap-1 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white"
                    >
                      <Check className="w-3.5 h-3.5" />
                      Approve
                    </button>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Manual Add Product Modal */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="w-full max-w-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between mb-4">
              <h2 className="text-lg font-semibold">Add affiliate product manually</h2>
              <button onClick={() => setShowAddModal(false)} className="p-1 text-slate-400 hover:text-slate-200">
                <X className="w-5 h-5" />
              </button>
            </div>
            <form onSubmit={handleManualSubmit} className="space-y-3.5 text-sm">
              <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Product title" required className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700" />
              <div className="grid grid-cols-2 gap-3">
                <input value={merchant} onChange={(e) => setMerchant(e.target.value)} placeholder="Merchant name" required className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700" />
                <select value={cat} onChange={(e) => setCat(e.target.value as ProductCategory)} className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 capitalize">
                  {CATEGORIES.map((c) => <option key={c} value={c}>{c.replace('_', ' ')}</option>)}
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <input type="number" step="0.01" value={price} onChange={(e) => setPrice(e.target.value)} placeholder="Current price (INR)" required className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700" />
                <input type="number" step="0.01" value={origPrice} onChange={(e) => setOrigPrice(e.target.value)} placeholder="Original price (optional)" className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700" />
              </div>
              <input value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} placeholder="Source URL (https://...)" required className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700" />
              <input value={affiliateUrl} onChange={(e) => setAffiliateUrl(e.target.value)} placeholder="Approved affiliate URL (https://...)" required className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700" />
              <textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Verified product specifications and details" className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700" />
              {formError && <p className="text-xs text-rose-500">{formError}</p>}
              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setShowAddModal(false)} className="px-4 py-2 text-xs rounded-lg border border-slate-300 dark:border-slate-700">Cancel</button>
                <button type="submit" className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 text-white hover:bg-emerald-500">Save as Draft</button>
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
            <input type="file" accept=".csv" onChange={handleCsvUpload} className="block w-full text-xs text-slate-500 file:mr-4 file:py-2 file:px-4 file:rounded-lg file:border-0 file:bg-emerald-600 file:text-white file:text-xs file:font-semibold" />
            {csvFeedback && <p className="text-xs text-emerald-600 dark:text-emerald-400">{csvFeedback}</p>}
          </div>
        </div>
      )}
    </div>
  );
}

interface NetworksViewProps {
  networks: AffiliateNetworkAccount[];
  onTestNetwork: (id: string) => void;
  onSaveTag: (id: string, partnerTag: string) => void;
}

export function AffiliateNetworksView({ networks, onTestNetwork, onSaveTag }: NetworksViewProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [tagInput, setTagInput] = useState('');

  return (
    <div className="space-y-6">
      <PageHeader
        title="Affiliate Networks"
        subtitle="Credentials are encrypted server-side with Fernet. Networks never report Connected until live access is verified."
      />

      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        {networks.map((net) => (
          <div key={net.id} className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">{net.name}</h2>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                  {net.region} · Limit {net.rateLimitPerMin}/min · {net.supportsApi ? 'Official API available' : 'Manual/CSV only'}
                </p>
              </div>
              <span className="text-xs font-medium capitalize text-amber-600 dark:text-amber-400 whitespace-nowrap">
                {net.status.replace(/_/g, ' ')}
              </span>
            </div>

            <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">{net.note}</p>

            {editingId === net.id ? (
              <div className="flex gap-2">
                <input
                  value={tagInput}
                  onChange={(e) => setTagInput(e.target.value)}
                  placeholder="Partner tag / publisher ID"
                  className="flex-1 px-3 py-1.5 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
                <button
                  onClick={() => {
                    onSaveTag(net.id, tagInput);
                    setEditingId(null);
                  }}
                  className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-600 text-white"
                >
                  Save
                </button>
              </div>
            ) : (
              <div className="flex items-center justify-between gap-3 pt-2 border-t border-slate-200 dark:border-slate-800/80">
                <span className="text-xs text-slate-500 dark:text-slate-400 font-mono">
                  {net.partnerTag ? `Tag: ${net.partnerTag}` : 'API secret stored on Django server only'}
                </span>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => {
                      setEditingId(net.id);
                      setTagInput(net.partnerTag || '');
                    }}
                    className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                  >
                    Configure
                  </button>
                  <button
                    onClick={() => onTestNetwork(net.id)}
                    className="px-3 py-1.5 text-xs font-medium rounded-lg bg-blue-600 hover:bg-blue-500 text-white"
                  >
                    Test
                  </button>
                </div>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
