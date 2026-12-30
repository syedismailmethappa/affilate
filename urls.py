[35mbackend/apps/analytics/migrations/0001_initial.py[m[36m:[m[32m67[m[36m:[m                ('delivered_[1;31mtelegram[m', models.BooleanField(default=False)),
[35mbackend/apps/analytics/migrations/0001_initial.py[m[36m:[m[32m80[m[36m:[m                ('channel_type', models.CharField(choices=[('[1;31mtelegram[m', '[1;31mTelegram[m Bot'), ('email', 'Email'), ('webhook', 'Webhook')], default='[1;31mtelegram[m', max_length=24)),
[35mbackend/apps/analytics/models.py[m[36m:[m[32m86[m[36m:[m        [1;31mTELEGRAM[m = "[1;31mtelegram[m", "[1;31mTelegram[m Bot"
[35mbackend/apps/analytics/models.py[m[36m:[m[32m91[m[36m:[m    channel_type = models.CharField(max_length=24, choices=ChannelType.choices, default=ChannelType.[1;31mTELEGRAM[m)
[35mbackend/apps/analytics/models.py[m[36m:[m[32m92[m[36m:[m    destination_id = models.CharField(max_length=240)  # e.g., [1;31mTelegram[m [1;31mchat_id[m
[35mbackend/apps/analytics/models.py[m[36m:[m[32m117[m[36m:[m    delivered_[1;31mtelegram[m = models.BooleanField(default=False)
[35mbackend/apps/analytics/serializers.py[m[36m:[m[32m29[m[36m:[m        fields = ["id", "workspace", "event_type", "severity", "title", "message", "is_read", "delivered_[1;31mtelegram[m", "created_at"]
[35mbackend/apps/analytics/services.py[m[36m:[m[32m1[m[36m:[m"""Analytics services: commission CSV import, formula-safe CSV export, PDF report, and [1;31mTelegram[m routing."""
[35mbackend/apps/analytics/services.py[m[36m:[m[32m128[m[36m:[mdef get_[1;31mtelegram[m_workspace_status(workspace) -> dict[str, Any]:
[35mbackend/apps/analytics/services.py[m[36m:[m[32m129[m[36m:[m    """Return workspace-scoped [1;31mTelegram[m readiness without exposing tokens."""
[35mbackend/apps/analytics/services.py[m[36m:[m[32m132[m[36m:[m        channel_type=NotificationChannel.ChannelType.[1;31mTELEGRAM[m,
[35mbackend/apps/analytics/services.py[m[36m:[m[32m134[m[36m:[m    has_server_token = bool((settings.[1;31mTELEGRAM[m_BOT_TOKEN or "").strip())
[35mbackend/apps/analytics/services.py[m[36m:[m[32m162[m[36m:[mdef send_workspace_[1;31mtelegram[m_message(workspace, text: str) -> bool:
[35mbackend/apps/analytics/services.py[m[36m:[m[32m163[m[36m:[m    """Send a [1;31mTelegram[m notification strictly scoped to the target workspace's configured chat."""
[35mbackend/apps/analytics/services.py[m[36m:[m[32m166[m[36m:[m        channel_type=NotificationChannel.ChannelType.[1;31mTELEGRAM[m,
[35mbackend/apps/analytics/services.py[m[36m:[m[32m172[m[36m:[m    token = channel.get_token() if channel.encrypted_token else settings.[1;31mTELEGRAM[m_BOT_TOKEN
[35mbackend/apps/analytics/services.py[m[36m:[m[32m173[m[36m:[m    [1;31mchat_id[m = (channel.destination_id or "").strip()
[35mbackend/apps/analytics/services.py[m[36m:[m[32m174[m[36m:[m    if not token or not [1;31mchat_id[m:
[35mbackend/apps/analytics/services.py[m[36m:[m[32m178[m[36m:[m        f"https://api.[1;31mtelegram[m.org/bot{token}/sendMessage",
[35mbackend/apps/analytics/services.py[m[36m:[m[32m179[m[36m:[m        json={"[1;31mchat_id[m": [1;31mchat_id[m, "text": f"[{workspace.name}]\n{text}"},
[35mbackend/apps/analytics/services.py[m[36m:[m[32m185[m[36m:[mdef send_workspace_[1;31mtelegram[m_test(workspace) -> dict[str, Any]:
[35mbackend/apps/analytics/services.py[m[36m:[m[32m186[m[36m:[m    """Send a harmless workspace-isolated connectivity test message via [1;31mTelegram[m Bot API."""
[35mbackend/apps/analytics/services.py[m[36m:[m[32m191[m[36m:[m        channel_type=NotificationChannel.ChannelType.[1;31mTELEGRAM[m,
[35mbackend/apps/analytics/services.py[m[36m:[m[32m198[m[36m:[m            "message": "No enabled [1;31mTelegram[m destination is configured for this workspace.",
[35mbackend/apps/analytics/services.py[m[36m:[m[32m200[m[36m:[m    token = channel.get_token() if channel.encrypted_token else settings.[1;31mTELEGRAM[m_BOT_TOKEN
[35mbackend/apps/analytics/services.py[m[36m:[m[32m205[m[36m:[m            "message": "[1;31mTELEGRAM[m_BOT_TOKEN is not configured for this server or workspace.",
[35mbackend/apps/analytics/services.py[m[36m:[m[32m209[m[36m:[m            f"https://api.[1;31mtelegram[m.org/bot{token}/sendMessage",
[35mbackend/apps/analytics/services.py[m[36m:[m[32m211[m[36m:[m                "[1;31mchat_id[m": channel.destination_id.strip(),
[35mbackend/apps/analytics/services.py[m[36m:[m[32m221[m[36m:[m                "message": "Test message delivered strictly to this workspace's [1;31mTelegram[m destination.",
[35mbackend/apps/analytics/services.py[m[36m:[m[32m226[m[36m:[m            "message": sanitize_error_message(f"[1;31mTelegram[m API returned HTTP {resp.status_code}."),
[35mbackend/apps/analytics/services.py[m[36m:[m[32m232[m[36m:[m            "message": sanitize_error_message(f"[1;31mTelegram[m delivery failed: {exc}"),
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m23[m[36m:[m  [1;31mTelegram[mTestResponse,
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m36[m[36m:[m  send[1;31mTelegram[mTestMessage,
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m153[m[36m:[m  const [[1;31mtelegram[mResult, set[1;31mTelegram[mResult] = useState<[1;31mTelegram[mTestResponse | null>(null);
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m154[m[36m:[m  const [[1;31mtelegram[mConfirmOpen, set[1;31mTelegram[mConfirmOpen] = useState(false);
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m292[m[36m:[m  const [1;31mtelegram[mMutation = useMutation({
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m293[m[36m:[m    mutationFn: () => send[1;31mTelegram[mTestMessage(baseUrl, liveWorkspaceId!, true),
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m295[m[36m:[m      set[1;31mTelegram[mConfirmOpen(false);
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m296[m[36m:[m      set[1;31mTelegram[mResult(res);
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m300[m[36m:[m      set[1;31mTelegram[mConfirmOpen(false);
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m301[m[36m:[m      set[1;31mTelegram[mResult({ ok: false, message: err.message });
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m329[m[36m:[m  const tg = data?.[1;31mtelegram[m;
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m421[m[36m:[m              Integration status, OAuth tokens, Cloudinary credential checks, and [1;31mTelegram[m destinations are loaded directly from your Django API ({baseUrl}). Preview data never pretends external accounts are connected.
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m864[m[36m:[m          {/* 4. [1;31mTelegram[m Bot Reports */}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m870[m[36m:[m                  <h2 className="text-base font-semibold">[1;31mTelegram[m Bot Reports</h2>
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m902[m[36m:[m            {[1;31mtelegram[mResult && (
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m905[m[36m:[m                  [1;31mtelegram[mResult.ok
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m910[m[36m:[m                {[1;31mtelegram[mResult.message}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m916[m[36m:[m                onClick={() => set[1;31mTelegram[mConfirmOpen(true)}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m917[m[36m:[m                disabled={!tg.ready || [1;31mtelegram[mMutation.isPending}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m920[m[36m:[m                {[1;31mtelegram[mMutation.isPending ? (
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m937[m[36m:[m      {/* Explicit Confirmation Modal for [1;31mTelegram[m Test Message */}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m938[m[36m:[m      {[1;31mtelegram[mConfirmOpen && tg && (
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m941[m[36m:[m          onClick={() => set[1;31mTelegram[mConfirmOpen(false)}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m950[m[36m:[m                <h3 className="text-base font-semibold">Confirm [1;31mTelegram[m Test Message</h3>
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m960[m[36m:[m                onClick={() => set[1;31mTelegram[mConfirmOpen(false)}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m966[m[36m:[m                onClick={() => [1;31mtelegram[mMutation.mutate()}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m967[m[36m:[m                disabled={[1;31mtelegram[mMutation.isPending}
[35msrc/components/IntegrationsView.tsx[m[36m:[m[32m970[m[36m:[m                {[1;31mtelegram[mMutation.isPending && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
[35msrc/components/LandingPage.tsx[m[36m:[m[32m205[m[36m:[m                ['22:00 IST', 'Daily performance report', '[1;31mTelegram[m Bot'],
[35msrc/components/WorkspaceViews.tsx[m[36m:[m[32m156[m[36m:[m        subtitle="Workspace-isolated operational alerts and daily [1;31mTelegram[m delivery records."
[35msrc/data/previewData.ts[m[36m:[m[32m35[m[36m:[m  [1;31mtelegram[mChatId: '',
[35msrc/data/previewData.ts[m[36m:[m[32m36[m[36m:[m  [1;31mtelegram[mDailyReportTime: '22:00',
[35msrc/data/previewData.ts[m[36m:[m[32m44[m[36m:[m    [1;31mtelegram[mUrl: 'https://t.me/',
[35msrc/data/previewData.ts[m[36m:[m[32m389[m[36m:[m    delivered[1;31mTelegram[m: false,
[35msrc/data/previewData.ts[m[36m:[m[32m399[m[36m:[m    delivered[1;31mTelegram[m: false,
[35msrc/data/previewData.ts[m[36m:[m[32m409[m[36m:[m    delivered[1;31mTelegram[m: false,
[35msrc/lib/api.ts[m[36m:[m[32m9[m[36m:[m  [1;31mTelegram[mTestResponse,
[35msrc/lib/api.ts[m[36m:[m[32m217[m[36m:[mexport function send[1;31mTelegram[mTestMessage(
[35msrc/lib/api.ts[m[36m:[m[32m221[m[36m:[m): Promise<[1;31mTelegram[mTestResponse> {
[35msrc/lib/api.ts[m[36m:[m[32m222[m[36m:[m  return apiRequest<[1;31mTelegram[mTestResponse>(baseUrl, '/publishing/[1;31mtelegram[m/test/', {
[35msrc/types.ts[m[36m:[m[32m155[m[36m:[m  delivered[1;31mTelegram[m: boolean;
[35msrc/types.ts[m[36m:[m[32m165[m[36m:[m  [1;31mtelegram[mUrl: string;
[35msrc/types.ts[m[36m:[m[32m187[m[36m:[m  [1;31mtelegram[mChatId: string;
[35msrc/types.ts[m[36m:[m[32m188[m[36m:[m  [1;31mtelegram[mDailyReportTime: string;
[35msrc/types.ts[m[36m:[m[32m246[m[36m:[mexport interface [1;31mTelegram[mIntegrationStatus {
[35msrc/types.ts[m[36m:[m[32m270[m[36m:[m  [1;31mtelegram[m: [1;31mTelegram[mIntegrationStatus;
[35msrc/types.ts[m[36m:[m[32m286[m[36m:[mexport interface [1;31mTelegram[mTestResponse {
