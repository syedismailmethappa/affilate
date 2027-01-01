const FORBIDDEN_SCRIPTS: Array<{ name: string; start: number; end: number }> = [
  { name: 'Devanagari', start: 0x0900, end: 0x097f },
  { name: 'Bengali', start: 0x0980, end: 0x09ff },
  { name: 'Gurmukhi', start: 0x0a00, end: 0x0a7f },
  { name: 'Gujarati', start: 0x0a80, end: 0x0aff },
  { name: 'Telugu', start: 0x0c00, end: 0x0c7f },
  { name: 'Kannada', start: 0x0c80, end: 0x0cff },
  { name: 'Malayalam', start: 0x0d00, end: 0x0d7f },
  { name: 'Arabic', start: 0x0600, end: 0x06ff },
  { name: 'Cyrillic', start: 0x0400, end: 0x04ff },
  { name: 'CJK', start: 0x4e00, end: 0x9fff },
];

const ACRONYMS_TA: Record<string, string> = {
  USB: 'யூ.எஸ்.பி',
  LED: 'எல்.இ.டி',
  OLED: 'ஓ.எல்.இ.டி',
  AMOLED: 'அமோலெட்',
  HD: 'எச்.டி',
  '4K': 'ஃபோர் கே',
  '5G': 'ஃபைவ் ஜி',
  ANC: 'ஏ.என்.சி',
  SSD: 'எஸ்.எஸ்.டி',
  RAM: 'ராம்',
  MRP: 'எம்.ஆர்.பி',
  INR: 'ரூபாய்',
};

export interface TamilValidationResult {
  valid: boolean;
  errors: string[];
  tamilRatio: number;
  normalizedText: string;
}

export function normalizeTamilSpeech(input: string): string {
  let text = input.replace(/(?<=\d),(?=\d)/g, '');
  text = text.replace(/₹/g, 'ரூபாய் ').replace(/Rs\.?\s*/gi, 'ரூபாய் ').replace(/%/g, ' சதவீதம்');
  for (const [k, v] of Object.entries(ACRONYMS_TA)) {
    text = text.replace(new RegExp(`\\b${k}\\b`, 'g'), v);
  }
  return text.replace(/\s+/g, ' ').trim();
}

export function validateTamilScript(text: string): TamilValidationResult {
  if (!text.trim()) {
    return { valid: false, errors: ['Narration text cannot be empty.'], tamilRatio: 0, normalizedText: '' };
  }
  const counts: Record<string, number> = {};
  let tamilChars = 0;
  let alphaChars = 0;

  for (const ch of text) {
    const cp = ch.codePointAt(0) ?? 0;
    if (cp >= 0x0b80 && cp <= 0x0bff) {
      tamilChars += 1;
      alphaChars += 1;
      continue;
    }
    const bad = FORBIDDEN_SCRIPTS.find((s) => cp >= s.start && cp <= s.end);
    if (bad) {
      counts[bad.name] = (counts[bad.name] ?? 0) + 1;
      alphaChars += 1;
    } else if (/\p{L}/u.test(ch)) {
      alphaChars += 1;
    }
  }

  const errors: string[] = [];
  for (const [script, count] of Object.entries(counts)) {
    errors.push(`Forbidden ${script} script detected (${count} chars) in Tamil narration.`);
  }
  if (tamilChars === 0) {
    errors.push('Tamil script characters are required when Tamil language or voice is selected.');
  }
  const ratio = alphaChars > 0 ? tamilChars / alphaChars : 0;
  if (alphaChars > 0 && ratio < 0.35) {
    errors.push(`Tamil script share is only ${Math.round(ratio * 100)}%. Refusing silent English fallback.`);
  }

  return {
    valid: errors.length === 0,
    errors,
    tamilRatio: Number(ratio.toFixed(2)),
    normalizedText: normalizeTamilSpeech(text),
  };
}

export function csvSafeCell(value: unknown): string {
  const s = value === null || value === undefined ? '' : String(value);
  if (s.length > 0 && ['=', '+', '-', '@', '\t', '\r'].includes(s[0])) {
    return `'${s}`;
  }
  return s;
}

export function escapeCsvRow(values: unknown[]): string {
  return values
    .map((v) => {
      const safe = csvSafeCell(v).replace(/"/g, '""');
      return /[",\n\r]/.test(safe) ? `"${safe}"` : safe;
    })
    .join(',');
}

export function downloadCsvFile(filename: string, headers: string[], rows: unknown[][]): void {
  const content = [escapeCsvRow(headers), ...rows.map(escapeCsvRow)].join('\n');
  const blob = new Blob([content], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.setAttribute('download', filename);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export function buildSrtPreview(script: string, durationSec = 24): string {
  const parts = script
    .split(/(?<=[.!?।])\s+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const lines = parts.length > 0 ? parts : [script.trim()];
  const totalChars = lines.reduce((acc, s) => acc + s.length, 0) || 1;
  const fmt = (sec: number) => {
    const ms = Math.round((sec % 1) * 1000);
    const t = Math.floor(sec);
    const h = String(Math.floor(t / 3600)).padStart(2, '0');
    const m = String(Math.floor((t % 3600) / 60)).padStart(2, '0');
    const s = String(t % 60).padStart(2, '0');
    return `${h}:${m}:${s},${String(ms).padStart(3, '0')}`;
  };
  let cursor = 0;
  return lines
    .map((line, idx) => {
      const share = Math.max(2, (line.length / totalChars) * durationSec);
      const end = idx === lines.length - 1 ? durationSec : Math.min(durationSec, cursor + share);
      const block = `${idx + 1}\n${fmt(cursor)} --> ${fmt(end)}\n${line}`;
      cursor = end;
      return block;
    })
    .join('\n\n');
}

export function isSafeHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:';
  } catch {
    return false;
  }
}

export function formatCurrency(amount: number, currency = 'INR'): string {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency,
    maximumFractionDigits: amount % 1 === 0 ? 0 : 2,
  }).format(amount);
}

interface PriceCheckProduct {
  networkSlug?: string;
  merchant?: string;
  sourceUrl?: string;
  affiliateUrl?: string;
  currentPrice: number;
  currency: string;
  priceAuthorized?: boolean;
}

export function isAmazonProduct(product: PriceCheckProduct): boolean {
  const fields = [product.networkSlug, product.merchant, product.sourceUrl, product.affiliateUrl]
    .filter(Boolean)
    .map((v) => String(v).toLowerCase());
  return fields.some((f) => f.includes('amazon') || f.includes('amzn.to') || f.includes('amzn.in'));
}

export function isProductPriceRestricted(product: PriceCheckProduct): boolean {
  return isAmazonProduct(product) && product.priceAuthorized !== true;
}

export function getPublicPriceLabel(product: PriceCheckProduct): string {
  if (isProductPriceRestricted(product)) {
    return 'Check price on Amazon';
  }
  return formatCurrency(product.currentPrice, product.currency);
}
