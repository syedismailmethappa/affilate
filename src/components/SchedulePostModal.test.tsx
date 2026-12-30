import test from 'node:test';
import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';

// Bootstrap DOM globals before loading react-dom/client so React attaches cleanly.
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: 'http://localhost:3000',
});
(globalThis as unknown as Record<string, unknown>).window = dom.window;
(globalThis as unknown as Record<string, unknown>).document = dom.window.document;
(globalThis as unknown as Record<string, unknown>).HTMLElement = dom.window.HTMLElement;
(globalThis as unknown as Record<string, unknown>).HTMLInputElement = dom.window.HTMLInputElement;
(globalThis as unknown as Record<string, unknown>).HTMLSelectElement = dom.window.HTMLSelectElement;
(globalThis as unknown as Record<string, unknown>).HTMLButtonElement = dom.window.HTMLButtonElement;
(globalThis as unknown as Record<string, unknown>).Event = dom.window.Event;
(globalThis as unknown as Record<string, unknown>).MouseEvent = dom.window.MouseEvent;
Object.defineProperty(globalThis, 'navigator', {
  value: dom.window.navigator,
  configurable: true,
});
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const React = await import('react');
const { act } = React;
const { createRoot } = await import('react-dom/client');
const { QueryClient, QueryClientProvider } = await import('@tanstack/react-query');
const { SchedulePostModal } = await import('./SchedulePostModal');
import type { ContentDraft, MediaAssetRecord, WorkspaceApiRecord } from '../types';

function makeWorkspaceResponse(overrides?: {
  liveAllowed?: boolean;
  globalPause?: boolean;
  role?: 'owner' | 'admin' | 'editor' | 'viewer';
}): WorkspaceApiRecord {
  const liveAllowed = overrides?.liveAllowed ?? true;
  const globalPause = overrides?.globalPause ?? !liveAllowed;
  return {
    id: 'ws-1',
    name: 'IsmaAffiliates',
    slug: 'isma-affiliates',
    timezone: 'Asia/Kolkata',
    currency: 'INR',
    preview_mode: false,
    automation_enabled: true,
    global_pause: globalPause,
    max_images_per_day: 6,
    max_reels_per_day: 2,
    prep_lead_minutes: 35,
    block_render_without_media_rights: false,
    affiliate_disclosure_en: 'Affiliate disclosure.',
    affiliate_disclosure_ta: 'வெளிப்படுத்தல்.',
    role: overrides?.role ?? 'owner',
    publishing_safeguards: {
      server: {
        dry_run: false,
        allow_live_publishing: true,
        enable_scheduled_live_publishing: true,
        automation_enabled: true,
      },
      workspace: {
        preview_mode: false,
        automation_enabled: true,
        global_pause: globalPause,
      },
      live_publishing_allowed: liveAllowed,
      effective_mode: liveAllowed ? 'live_permitted' : 'dry_run_only',
      blockers: liveAllowed ? [] : ['Workspace is paused (global pause is active).'],
      reason: liveAllowed ? 'Live publishing permitted.' : 'Workspace is paused (global pause is active).',
    },
  };
}

function makeDraft(id = 'draft-1', assetId = 'asset-img-1'): ContentDraft {
  return {
    id,
    productId: 'prod-1',
    productTitle: 'Studio Headphones',
    language: 'en',
    recommendation: 'Recommended for crisp audio.',
    shortCaption: 'Crisp studio headphones with affiliate disclosure.',
    features: ['Closed-back design'],
    advantages: ['Clear sound'],
    limitations: ['Wired only'],
    callToAction: 'Check latest price.',
    hashtags: ['#deals'],
    reelNarration: '',
    storyContent: '',
    disclosure: 'Affiliate disclosure.',
    validationPassed: true,
    validationErrors: [],
    modelUsed: 'gemini-2.5-flash',
    status: 'approved',
    mediaAssetId: assetId,
    mediaAssetDetail: {
      id: assetId,
      asset_type: 'image',
      storage_url: 'https://res.cloudinary.com/demo/image/upload/v1/promo.png',
      width: 1080,
      height: 1080,
      used_text_only_fallback: false,
      verified_by_ffprobe: true,
    },
    createdAt: '2026-12-30T00:00:00Z',
    updatedAt: '2026-12-30T00:00:00Z',
  };
}

const IMAGE_ASSET: MediaAssetRecord = {
  id: 'asset-img-1',
  workspace: 'ws-1',
  product: 'prod-1',
  asset_type: 'image',
  storage_url: 'https://res.cloudinary.com/demo/image/upload/v1/promo.png',
  cloudinary_public_id: 'demo/promo',
  width: 1080,
  height: 1080,
  used_text_only_fallback: false,
  verified_by_ffprobe: true,
  codec_info: { kind: 'rendered_promo' },
  created_at: '2026-12-30T00:00:00Z',
};

async function flush() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 25));
  });
}

function findButton(container: HTMLElement, text: string): HTMLButtonElement {
  const match = Array.from(container.querySelectorAll('button')).find((b) =>
    (b.textContent || '').includes(text)
  );
  assert.ok(match, `Expected to find button containing "${text}"`);
  return match;
}

function setNativeValue(el: HTMLInputElement | HTMLSelectElement, value: string) {
  const lastValue = el.value;
  const proto =
    el instanceof dom.window.HTMLSelectElement
      ? dom.window.HTMLSelectElement.prototype
      : dom.window.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  setter?.call(el, value);
  const tracker = (el as unknown as { _valueTracker?: { setValue: (v: string) => void } })._valueTracker;
  if (tracker) {
    tracker.setValue(lastValue);
  }
  el.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  el.dispatchEvent(new dom.window.Event('change', { bubbles: true }));
}

test('Live Publishing stays selected across re-renders, unstable refs, and query refreshes; falls back when gates close', async () => {
  let wsPayload = makeWorkspaceResponse({ liveAllowed: true, role: 'owner' });

  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes('/auth/workspaces/ws-1/')) {
      return new Response(JSON.stringify(wsPayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (url.includes('/automation/scheduled-posts/')) {
      return new Response(JSON.stringify([]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return new Response(JSON.stringify({}), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof fetch;

  const container = document.getElementById('root')!;
  const root = createRoot(container);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  const renderModal = async (props: Partial<React.ComponentProps<typeof SchedulePostModal>> = {}) => {
    await act(async () => {
      root.render(
        React.createElement(
          QueryClientProvider,
          { client: queryClient },
          React.createElement(SchedulePostModal, {
            open: true,
            onClose: () => {},
            apiBaseUrl: 'https://api.example.com/api/v1',
            workspaceId: 'ws-1',
            productId: 'prod-1',
            productTitle: 'Studio Headphones',
            draft: makeDraft('draft-1', 'asset-img-1'),
            mediaAssets: [IMAGE_ASSET],
            dryRun: false,
            ...props,
          })
        )
      );
    });
    await flush();
  };

  try {
    await renderModal();

    // 1. Default selection is DRY_RUN and preview reflects simulation mode.
    assert.ok(container.textContent?.includes('Creates a DRY_RUN publish_post simulation job'));
    const liveBtn = findButton(container, 'Live Publishing');
    assert.equal(liveBtn.disabled, false, 'Live Publishing should be clickable for owner with open gates');

    // 2. Click Live Publishing -> remains selected, shows confirmation box, updates preview text & submit label.
    await act(async () => {
      liveBtn.click();
    });
    await flush();

    assert.ok(
      container.textContent?.includes('Creates a LIVE publish_post job for Instagram'),
      'Media preview should reflect LIVE mode after selection'
    );
    assert.ok(
      container.textContent?.includes('Schedule Live Post'),
      'Submit button should reflect LIVE mode'
    );

    const confirmBox = container.querySelector('input[type="checkbox"]') as HTMLInputElement;
    assert.ok(confirmBox, 'Expected explicit live publishing confirmation checkbox');
    assert.equal(confirmBox.checked, false);

    // 3. Enter custom date, time, and check confirmation.
    const dateInput = container.querySelector('input[type="date"]') as HTMLInputElement;
    const timeInput = container.querySelector('input[type="time"]') as HTMLInputElement;
    await act(async () => {
      setNativeValue(dateInput, '2027-01-15');
      setNativeValue(timeInput, '18:30');
      confirmBox.click();
    });
    await flush();
    assert.equal(confirmBox.checked, true);
    assert.equal(dateInput.value, '2027-01-15');
    assert.equal(timeInput.value, '18:30');

    // 4. Re-render with fresh approvedDrafts array ref, cloned draft object, and new default props.
    await renderModal({
      draft: makeDraft('draft-1', 'asset-img-1'),
      approvedDrafts: [makeDraft('draft-1', 'asset-img-1')],
      mediaAssets: [{ ...IMAGE_ASSET }],
      defaultAssetId: '',
      defaultContentKind: 'reel',
    });

    assert.ok(
      container.textContent?.includes('Schedule Live Post'),
      'Live Publishing must stay selected across unstable array/object re-renders'
    );
    assert.equal((container.querySelector('input[type="checkbox"]') as HTMLInputElement).checked, true);
    assert.equal((container.querySelector('input[type="date"]') as HTMLInputElement).value, '2027-01-15');
    assert.equal((container.querySelector('input[type="time"]') as HTMLInputElement).value, '18:30');

    // 5. Clearing media asset intentionally stays cleared across re-renders.
    const selects = container.querySelectorAll('select');
    const assetSelect = selects[selects.length - 1] as HTMLSelectElement;
    await act(async () => {
      setNativeValue(assetSelect, '');
    });
    await flush();
    assert.equal(assetSelect.value, '');

    await renderModal({
      draft: makeDraft('draft-1', 'asset-img-1'),
      approvedDrafts: [],
      mediaAssets: [{ ...IMAGE_ASSET }],
    });
    const selectsAfter = container.querySelectorAll('select');
    const assetSelectAfter = selectsAfter[selectsAfter.length - 1] as HTMLSelectElement;
    assert.equal(assetSelectAfter.value, '', 'Intentionally cleared asset must not be overwritten');
    assert.ok(container.textContent?.includes('Schedule Live Post'));

    // 6. React Query refresh with live gates still open preserves Live Publishing + confirmation + inputs.
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: ['workspace-detail'] });
      await queryClient.refetchQueries({ queryKey: ['workspace-scheduled-posts'] });
    });
    await flush();
    assert.ok(
      container.textContent?.includes('Schedule Live Post'),
      'Live Publishing must survive React Query refreshes when gates stay open'
    );
    assert.equal((container.querySelector('input[type="checkbox"]') as HTMLInputElement).checked, true);

    // 7. When backend safeguards close (global_pause=true), modal automatically falls back to DRY_RUN.
    wsPayload = makeWorkspaceResponse({ liveAllowed: false, globalPause: true, role: 'owner' });
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: ['workspace-detail'] });
    });
    await flush();
    assert.equal(findButton(container, 'Live Publishing').disabled, true);
    assert.ok(
      container.textContent?.includes('Schedule (DRY_RUN)'),
      'Closing backend safeguards must fall back to DRY_RUN'
    );
    assert.equal(
      container.querySelector('input[type="checkbox"]'),
      null,
      'Live confirmation checkbox must disappear after DRY_RUN fallback'
    );

    // 8. Re-open gates, select live again, then switch draft identity -> resets safely to DRY_RUN.
    wsPayload = makeWorkspaceResponse({ liveAllowed: true, role: 'owner' });
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: ['workspace-detail'] });
    });
    await flush();
    await act(async () => {
      findButton(container, 'Live Publishing').click();
    });
    await flush();
    assert.ok(container.textContent?.includes('Schedule Live Post'));

    await renderModal({
      draft: makeDraft('draft-2', 'asset-img-1'),
      approvedDrafts: [makeDraft('draft-2', 'asset-img-1')],
      mediaAssets: [IMAGE_ASSET],
    });
    assert.ok(
      container.textContent?.includes('Schedule (DRY_RUN)'),
      'Switching to a different draft ID must safely re-initialize to DRY_RUN'
    );
    assert.ok(container.textContent?.includes('Creates a DRY_RUN publish_post simulation job'));
  } finally {
    await act(async () => {
      root.unmount();
    });
    queryClient.clear();
    globalThis.fetch = originalFetch;
  }
});
