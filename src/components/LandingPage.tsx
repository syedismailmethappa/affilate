import { ArrowRight, CheckCircle2, Globe, ShieldCheck } from 'lucide-react';
import { AppRoute } from '../types';
import { HERO_IMAGE } from '../data/previewData';
import { SafeImage } from './ui';

interface LandingPageProps {
  onNavigate: (route: AppRoute) => void;
}

const CAPABILITIES = [
  {
    index: '01.',
    title: 'Authorized Catalogs & Manual Imports',
    detail:
      'Manage Amazon Associates India, EarnKaro, Cuelinks, Admitad, vCommission, and custom partner programs with CSV imports before API access is approved.',
  },
  {
    index: '02.',
    title: 'Verified Tamil & English AI Copy',
    detail:
      'Generate original recommendations, Reel narrations, and story captions strictly from verified product facts with automatic affiliate disclosures and script validation.',
  },
  {
    index: '03.',
    title: 'FFmpeg Reels & Branded Graphics',
    detail:
      'Render 1080×1080, 1080×1350, and 1080×1920 promotions with HarfBuzz Tamil shaping, synchronized SRT/ASS subtitles, and narration-only voices.',
  },
  {
    index: '04.',
    title: '24/7 Cloud Scheduling & Safeguards',
    detail:
      'Persistent Django job queue orchestrated by Cloudflare Workers and Durable Object locks. Starts in safe preview mode with explicit live publishing gates.',
  },
];

export function LandingPage({ onNavigate }: LandingPageProps) {
  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#060D1A] text-slate-900 dark:text-slate-100">
      {/* Strict 3-zone Top Bar Contract */}
      <header className="sticky top-0 z-30 bg-slate-50/90 dark:bg-[#060D1A]/90 backdrop-blur border-b border-slate-200 dark:border-slate-800/80">
        <div className="max-w-6xl mx-auto px-6 h-16 flex items-center justify-between gap-8">
          <a
            href="#top"
            className="text-lg font-bold tracking-tight text-slate-900 dark:text-slate-100 whitespace-nowrap shrink-0"
          >
            AffiliatePilot AI
          </a>

          <nav className="hidden md:flex items-center gap-7 text-sm font-medium text-slate-600 dark:text-slate-300">
            <a href="#capabilities" className="hover:text-emerald-600 dark:hover:text-emerald-400 transition-colors whitespace-nowrap shrink-0">
              Capabilities
            </a>
            <a href="#workflow" className="hover:text-emerald-600 dark:hover:text-emerald-400 transition-colors whitespace-nowrap shrink-0">
              Automation
            </a>
            <button
              onClick={() => onNavigate('storefront')}
              className="hover:text-emerald-600 dark:hover:text-emerald-400 transition-colors whitespace-nowrap shrink-0"
            >
              Storefront
            </button>
            <button
              onClick={() => onNavigate('signin')}
              className="hover:text-emerald-600 dark:hover:text-emerald-400 transition-colors whitespace-nowrap shrink-0"
            >
              Sign In
            </button>
          </nav>

          <button
            onClick={() => onNavigate('dashboard')}
            className="px-4 py-2 text-sm font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white transition-colors whitespace-nowrap shrink-0"
          >
            Open Workspace
          </button>
        </div>
      </header>

      <main id="top">
        {/* Hero Split */}
        <section className="max-w-6xl mx-auto px-6 pt-16 pb-20 lg:pt-24 lg:pb-24">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-12 items-stretch">
            <div className="lg:col-span-6 flex flex-col justify-center gap-6">
              <p className="text-xs font-medium text-emerald-600 dark:text-emerald-400">
                Cloud Affiliate Automation · Tamil & English · Safe Preview Defaults
              </p>
              <h1 className="text-4xl lg:text-5xl font-bold tracking-tight leading-[1.12] text-slate-900 dark:text-slate-100">
                Run verified affiliate marketing around the clock.
              </h1>
              <p className="text-base text-slate-600 dark:text-slate-300 leading-relaxed max-w-xl">
                Discover eligible products from authorized catalogs, draft compliant Tamil and English promotions with Gemini, render vertical Reels via FFmpeg, schedule social posts on Asia/Kolkata slots, and track actual reported commissions without leaving your laptop running.
              </p>
              <div className="flex flex-wrap items-center gap-4 pt-2">
                <button
                  onClick={() => onNavigate('signup')}
                  className="inline-flex items-center gap-2 px-5 py-2.5 text-sm font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white transition-colors whitespace-nowrap shrink-0"
                >
                  Create Workspace
                  <ArrowRight className="w-4 h-4" />
                </button>
                <button
                  onClick={() => onNavigate('storefront')}
                  className="inline-flex items-center gap-2 px-5 py-2.5 text-sm font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800/70 transition-colors whitespace-nowrap shrink-0"
                >
                  <Globe className="w-4 h-4" />
                  Preview Storefront
                </button>
              </div>
              <div className="pt-4 border-t border-slate-200 dark:border-slate-800/80 grid grid-cols-3 gap-4 text-xs text-slate-500 dark:text-slate-400">
                <div>
                  <span className="block text-base font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100">6 + 2</span>
                  Daily image & Reel cap
                </div>
                <div>
                  <span className="block text-base font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100">26</span>
                  Normalized DB models
                </div>
                <div>
                  <span className="block text-base font-semibold font-mono tabular-nums text-slate-900 dark:text-slate-100">IST</span>
                  Default schedule zone
                </div>
              </div>
            </div>

            <div className="lg:col-span-6 relative rounded-2xl overflow-hidden border border-slate-200 dark:border-slate-800/80 min-h-[340px]">
              <SafeImage
                src={HERO_IMAGE}
                alt="Minimalist architectural studio with laptop overseeing affiliate automation"
                className="w-full h-full object-cover"
              />
              <div className="absolute inset-0 bg-gradient-to-t from-[#060D1A]/85 via-[#060D1A]/20 to-transparent" />
              <div className="absolute bottom-0 left-0 right-0 p-6 flex items-end justify-between gap-4">
                <div>
                  <p className="text-xs text-emerald-300 font-medium">Django 5.2 LTS · Neon PostgreSQL · Cloudflare Workers</p>
                  <p className="text-sm text-white/95 font-medium mt-1">
                    Preview mode enabled by default before live OAuth or affiliate API approval.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Numbered Capabilities */}
        <section id="capabilities" className="border-t border-slate-200 dark:border-slate-800/80 bg-white dark:bg-[#091121]">
          <div className="max-w-6xl mx-auto px-6 py-20">
            <div className="max-w-2xl mb-12">
              <h2 className="text-2xl lg:text-3xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
                Built for ethical, auditable affiliate operations.
              </h2>
              <p className="text-sm text-slate-600 dark:text-slate-400 mt-2">
                Every stage separates preview fixtures from verified production data and checks media rights, offer validity, and publishing permissions before executing.
              </p>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-12 gap-y-10">
              {CAPABILITIES.map((cap) => (
                <div key={cap.index} className="pb-8 border-b border-slate-200 dark:border-slate-800/80">
                  <h3 className="text-lg font-semibold text-slate-900 dark:text-slate-100">
                    <span className="font-mono text-emerald-600 dark:text-emerald-400 mr-2">{cap.index}</span>
                    {cap.title}
                  </h3>
                  <p className="text-sm text-slate-600 dark:text-slate-400 mt-2 leading-relaxed">{cap.detail}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* Daily IST Cadence */}
        <section id="workflow" className="max-w-6xl mx-auto px-6 py-20">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-12">
            <div className="lg:col-span-5">
              <h2 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
                Editable Asia/Kolkata publishing cadence.
              </h2>
              <p className="text-sm text-slate-600 dark:text-slate-400 mt-3 leading-relaxed">
                Each scheduled slot prepares content 35 minutes early, rechecks stock, price, and offer expiration, and skips ineligible items with a clear audit reason instead of publishing stale deals.
              </p>
              <div className="mt-6 space-y-2.5 text-sm text-slate-700 dark:text-slate-300">
                <div className="flex items-center gap-2.5">
                  <ShieldCheck className="w-4 h-4 text-emerald-500 shrink-0" />
                  <span>Server-side Fernet encryption for credentials & OAuth tokens</span>
                </div>
                <div className="flex items-center gap-2.5">
                  <CheckCircle2 className="w-4 h-4 text-blue-500 shrink-0" />
                  <span>Manual reconciliation gate prevents duplicate social posts</span>
                </div>
                <div className="flex items-center gap-2.5">
                  <CheckCircle2 className="w-4 h-4 text-purple-500 shrink-0" />
                  <span>Strict Tamil script check rejects Devanagari and Bengali text</span>
                </div>
              </div>
            </div>

            <div className="lg:col-span-7 divide-y divide-slate-200 dark:divide-slate-800/80 border-y border-slate-200 dark:border-slate-800/80">
              {[
                ['08:00 IST', 'Morning product recommendation', 'Image · English'],
                ['10:00 IST', 'Product Reel (1080×1920 MP4)', 'Reel · Tamil'],
                ['12:00 IST', 'Budget product post', 'Image · English'],
                ['14:00 IST', 'Featured product post', 'Image · Tamil'],
                ['16:00 IST', 'New verified offer', 'Image · English'],
                ['18:00 IST', 'Evening promotion', 'Image · Tamil'],
                ['20:00 IST', 'Product Reel (1080×1920 MP4)', 'Reel · English'],
                ['22:00 IST', 'Daily performance report', 'Telegram Bot'],
              ].map(([time, label, kind]) => (
                <div key={time} className="py-3.5 flex items-center justify-between gap-4 text-sm">
                  <div className="flex items-center gap-6 min-w-0">
                    <span className="font-mono tabular-nums text-emerald-600 dark:text-emerald-400 shrink-0">{time}</span>
                    <span className="text-slate-800 dark:text-slate-200 truncate">{label}</span>
                  </div>
                  <span className="text-xs text-slate-500 dark:text-slate-400 whitespace-nowrap shrink-0">{kind}</span>
                </div>
              ))}
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-slate-200 dark:border-slate-800/80 py-8">
        <div className="max-w-6xl mx-auto px-6 flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-slate-500 dark:text-slate-400">
          <span>AffiliatePilot AI · Automated Affiliate Operations</span>
          <div className="flex items-center gap-5">
            <button onClick={() => onNavigate('storefront')} className="hover:text-slate-900 dark:hover:text-slate-200">
              Public Storefront
            </button>
            <button onClick={() => onNavigate('signin')} className="hover:text-slate-900 dark:hover:text-slate-200">
              Sign In
            </button>
            <button onClick={() => onNavigate('dashboard')} className="hover:text-slate-900 dark:hover:text-slate-200">
              Dashboard
            </button>
          </div>
        </div>
      </footer>
    </div>
  );
}
