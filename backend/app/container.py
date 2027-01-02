"""Composition root: builds the application's services from settings (dependencies are explicit)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from redis.asyncio import Redis

from app.core.clock import Clock, SystemClock
from app.core.config import ConfigurationError, Settings
from app.core.ratelimit import RateLimiter
from app.domains.agents.activity import ActivityService
from app.domains.agents.approvals import ApprovalService
from app.domains.agents.controls import AgentControlService
from app.domains.agents.evals.service import EvalService
from app.domains.agents.feedback import FeedbackService
from app.domains.agents.notifications import NotificationService
from app.domains.agents.runs import RunService
from app.domains.assets.library import AssetLibrary
from app.domains.assets.media_urls import MediaUrlService
from app.domains.assets.uploads import UploadService
from app.domains.audit.service import AuditWriter
from app.domains.automations.service import AutomationService
from app.domains.clients.cancellation import CancellationService
from app.domains.clients.clients import ClientService
from app.domains.clients.drafts import ClientDraftService
from app.domains.clients.invoices import InvoiceService
from app.domains.clients.overrides import OverrideService
from app.domains.clients.payments import PaymentService
from app.domains.clients.previews import PreviewService
from app.domains.clients.profile import ProfileService
from app.domains.clients.project_service import ClientProjectService
from app.domains.clients.proofs import ProofIntake, ProofService
from app.domains.clients.quotes import QuoteService
from app.domains.clients.rate_card import RateCardService
from app.domains.clients.receipts import ReceiptService
from app.domains.clients.refunds import RefundService
from app.domains.clients.reports import ReportService as ClientReportService
from app.domains.clients.task_links import ClientTaskLinkService
from app.domains.clients.video_service import ClientVideoService
from app.domains.creative.briefs import BriefService
from app.domains.creative.projects import ProjectService
from app.domains.creative.renders import RenderService
from app.domains.creative.review import ReviewService
from app.domains.creative.storyboards import StoryboardService
from app.domains.creative.versions import VersionService
from app.domains.delivery.redeem import RedeemService
from app.domains.delivery.service import DeliveryService
from app.domains.finance.expenses import ExpenseService
from app.domains.finance.months import MonthService
from app.domains.finance.proofs import ExpenseProofService
from app.domains.finance.reports import FinanceReportService
from app.domains.identity.admin import UserAdminService
from app.domains.identity.authz import Authorizer
from app.domains.identity.login import LoginService
from app.domains.identity.oidc import OidcClient
from app.domains.identity.sessions import SessionPolicy, SessionService
from app.domains.insights.overview import OverviewService
from app.domains.insights.service import InsightService
from app.domains.integrations.service import IntegrationService
from app.domains.knowledge.documents import KnowledgeService
from app.domains.knowledge.search import KnowledgeSearch
from app.domains.kopi.adjustments import StockCountService
from app.domains.kopi.cash import CashService
from app.domains.kopi.catalog import CatalogService
from app.domains.kopi.channels import ChannelService
from app.domains.kopi.customers import CustomerService
from app.domains.kopi.day_close import DayCloseService
from app.domains.kopi.discounts import DiscountService
from app.domains.kopi.drafts import KopiDraftService
from app.domains.kopi.inventory import StockService
from app.domains.kopi.menu import MenuService
from app.domains.kopi.orders import OrderService
from app.domains.kopi.payments import PaymentService as KopiPaymentService
from app.domains.kopi.payouts import PayoutService
from app.domains.kopi.prices import PriceService
from app.domains.kopi.production import ProductionService
from app.domains.kopi.receipt_voids import ReceiptVoidService
from app.domains.kopi.receipts import ReceiptService as KopiReceiptService
from app.domains.kopi.recipes import RecipeService
from app.domains.kopi.refunds import RefundService as KopiRefundService
from app.domains.kopi.reports import ReportService as KopiReportService
from app.domains.kopi.settings import KopiSettingsService
from app.domains.kopi.waste import WasteService
from app.domains.marketing.campaigns import CampaignService
from app.domains.marketing.costs import CostService
from app.domains.marketing.metrics import MetricsService
from app.domains.marketing.posts import PostService
from app.domains.marketing.voice import BrandVoiceService
from app.domains.office.overview import OfficeOverviewService
from app.domains.privacy.requests import PrivacyService
from app.domains.publishing.post_requests import PostRequestService
from app.domains.publishing.publications import PublicationService
from app.domains.search.service import SearchService
from app.domains.stock.ideas import IdeaService
from app.domains.stock.items import StockItemService
from app.domains.stock.metadata import MetadataService
from app.domains.stock.package import PackageService
from app.domains.stock.platforms import PlatformService
from app.domains.stock.reports import ReportService
from app.domains.stock.royalties.service import RoyaltyService
from app.domains.stock.submissions import SubmissionService
from app.domains.system.nightly import NightlyChecks
from app.domains.system.service import SystemHealthService
from app.domains.tasks.service import TaskService
from app.domains.video.captions import CaptionService
from app.domains.video.finals import FinalService
from app.domains.video.projects import VideoService
from app.infrastructure.db import Database
from app.infrastructure.storage import ObjectStorage


@dataclass
class Services:
    settings: Settings
    clock: Clock
    database: Database
    redis: Redis
    http: httpx.AsyncClient
    storage: ObjectStorage
    audit: AuditWriter
    authorizer: Authorizer
    sessions: SessionService
    oidc: OidcClient
    login: LoginService
    limiter: RateLimiter
    users: UserAdminService
    tasks: TaskService
    office: OfficeOverviewService
    agent_controls: AgentControlService
    approvals: ApprovalService
    agent_runs: RunService
    agent_evals: EvalService
    automations: AutomationService
    agent_feedback: FeedbackService
    insights: InsightService
    insights_overview: OverviewService
    notifications: NotificationService
    activity: ActivityService
    uploads: UploadService
    media_urls: MediaUrlService
    asset_library: AssetLibrary
    creative_projects: ProjectService
    creative_briefs: BriefService
    creative_storyboards: StoryboardService
    creative_renders: RenderService
    creative_versions: VersionService
    creative_review: ReviewService
    deliveries: DeliveryService
    delivery_redeem: RedeemService
    stock_ideas: IdeaService
    video_finals: FinalService
    video_captions: CaptionService
    videos: VideoService
    stock_items: StockItemService
    stock_metadata: MetadataService
    stock_platforms: PlatformService
    stock_submissions: SubmissionService
    stock_packages: PackageService
    publications: PublicationService
    post_requests: PostRequestService
    posts: PostService
    post_metrics: MetricsService
    campaigns: CampaignService
    brand_voice: BrandVoiceService
    campaign_costs: CostService
    finance_expenses: ExpenseService
    finance_proofs: ExpenseProofService
    finance_months: MonthService
    knowledge: KnowledgeService
    knowledge_search: KnowledgeSearch
    privacy: PrivacyService
    system_health: SystemHealthService
    nightly_checks: NightlyChecks
    search: SearchService
    integrations: IntegrationService
    finance_reports: FinanceReportService
    stock_royalties: RoyaltyService
    stock_reports: ReportService
    clients: ClientService
    client_rate_cards: RateCardService
    client_profiles: ProfileService
    client_quotes: QuoteService
    client_projects: ClientProjectService
    client_videos: ClientVideoService
    client_overrides: OverrideService
    client_previews: PreviewService
    client_invoices: InvoiceService
    client_files: ProofService
    client_payments: PaymentService
    client_receipts: ReceiptService
    client_cancellation: CancellationService
    client_refunds: RefundService
    client_reports: ClientReportService
    client_task_links: ClientTaskLinkService
    client_drafts: ClientDraftService
    kopi_settings: KopiSettingsService
    kopi_catalog: CatalogService
    kopi_customers: CustomerService
    kopi_channels: ChannelService
    kopi_prices: PriceService
    kopi_recipes: RecipeService
    kopi_stock: StockService
    kopi_receipts: KopiReceiptService
    kopi_receipt_voids: ReceiptVoidService
    kopi_waste: WasteService
    kopi_production: ProductionService
    kopi_stock_counts: StockCountService
    kopi_menu: MenuService
    kopi_orders: OrderService
    kopi_discounts: DiscountService
    kopi_payments: KopiPaymentService
    kopi_refunds: KopiRefundService
    kopi_cash: CashService
    kopi_day_closes: DayCloseService
    kopi_payouts: PayoutService
    kopi_reports: KopiReportService
    kopi_drafts: KopiDraftService

    @classmethod
    def build(
        cls,
        settings: Settings,
        *,
        clock: Clock | None = None,
        http: httpx.AsyncClient | None = None,
        redis: Redis | None = None,
        database: Database | None = None,
        storage: ObjectStorage | None = None,
    ) -> Services:
        clock = clock or SystemClock()
        storage = storage or object_storage(settings)
        database = database or Database(
            settings.async_database_url,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            statement_timeout_ms=settings.db_statement_timeout_ms,
        )
        redis = redis or Redis.from_url(
            settings.redis_url.get_secret_value(),
            socket_timeout=2.0,
            socket_connect_timeout=2.0,
            health_check_interval=30,
        )
        http = http or httpx.AsyncClient(
            timeout=settings.oidc_http_timeout_seconds,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=5),
        )
        audit = AuditWriter(database, settings.audit_keyring, clock)
        authorizer = Authorizer(audit)
        sessions = SessionService(SessionPolicy.from_settings(settings), clock)
        oidc = OidcClient(settings, http, clock)
        limiter = RateLimiter(redis, clock)
        approvals = ApprovalService(
            authorizer=authorizer,
            clock=clock,
            max_job_attempts=settings.agent_job_max_attempts,
            has_fresh_mfa=sessions.has_fresh_mfa,
        )
        media_urls = MediaUrlService(
            authorizer=authorizer, storage=storage, clock=clock, settings=settings, limiter=limiter
        )
        proof_intake = ProofIntake(
            clock=clock, limiter=limiter, uploads_per_hour=settings.client_proof_uploads_per_user_per_hour
        )
        asset_library = AssetLibrary(authorizer=authorizer, clock=clock, media_urls=media_urls)
        stock_items = StockItemService(authorizer=authorizer, clock=clock)
        creative_projects = ProjectService(authorizer=authorizer, clock=clock, asset_library=asset_library)
        client_projects = ClientProjectService(authorizer=authorizer, clock=clock)
        agent_controls = AgentControlService(authorizer=authorizer, clock=clock, settings=settings)
        agent_feedback = FeedbackService(authorizer=authorizer, clock=clock)
        stock_reports = ReportService(authorizer=authorizer)
        client_reports = ClientReportService(authorizer=authorizer, clock=clock)
        kopi_reports = KopiReportService(authorizer=authorizer, clock=clock)
        return cls(
            settings=settings,
            clock=clock,
            database=database,
            redis=redis,
            http=http,
            storage=storage,
            audit=audit,
            authorizer=authorizer,
            sessions=sessions,
            oidc=oidc,
            login=LoginService(
                settings=settings,
                oidc=oidc,
                redis=redis,
                database=database,
                audit=audit,
                sessions=sessions,
                clock=clock,
            ),
            limiter=limiter,
            users=UserAdminService(
                sessions=sessions, authorizer=authorizer, clock=clock, issuer=settings.oidc_issuer
            ),
            tasks=TaskService(authorizer=authorizer, clock=clock),
            office=OfficeOverviewService(authorizer=authorizer, clock=clock),
            agent_controls=agent_controls,
            approvals=approvals,
            agent_runs=RunService(
                authorizer=authorizer, clock=clock, settings=settings, limiter=limiter, approvals=approvals
            ),
            agent_evals=EvalService(
                authorizer=authorizer, clock=clock, settings=settings, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            automations=AutomationService(
                authorizer=authorizer, clock=clock, settings=settings, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            agent_feedback=agent_feedback,
            insights=InsightService(authorizer=authorizer, clock=clock),
            insights_overview=OverviewService(
                authorizer=authorizer,
                clock=clock,
                kopi=kopi_reports,
                clients=client_reports,
                stock=stock_reports,
                controls=agent_controls,
                feedback=agent_feedback,
            ),
            notifications=NotificationService(clock=clock),
            activity=ActivityService(authorizer=authorizer),
            uploads=UploadService(
                authorizer=authorizer, storage=storage, clock=clock, settings=settings, limiter=limiter
            ),
            media_urls=media_urls,
            asset_library=asset_library,
            creative_projects=creative_projects,
            creative_briefs=BriefService(authorizer=authorizer, clock=clock),
            creative_storyboards=StoryboardService(
                authorizer=authorizer, clock=clock, limits=settings.media_limits
            ),
            creative_renders=RenderService(authorizer=authorizer, clock=clock, limits=settings.media_limits),
            creative_versions=VersionService(authorizer=authorizer, clock=clock, media_urls=media_urls),
            creative_review=ReviewService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            deliveries=DeliveryService(
                authorizer=authorizer,
                clock=clock,
                has_fresh_mfa=sessions.has_fresh_mfa,
                base_url=settings.app_base_url,
            ),
            delivery_redeem=RedeemService(
                database=database,
                audit=audit,
                limiter=limiter,
                media_urls=media_urls,
                clock=clock,
                settings=settings,
            ),
            stock_ideas=IdeaService(authorizer=authorizer, clock=clock),
            video_finals=FinalService(authorizer=authorizer, clock=clock),
            video_captions=CaptionService(
                authorizer=authorizer, clock=clock, settings=settings, limiter=limiter
            ),
            videos=VideoService(
                authorizer=authorizer,
                clock=clock,
                settings=settings,
                limiter=limiter,
                media_urls=media_urls,
                has_fresh_mfa=sessions.has_fresh_mfa,
            ),
            stock_items=stock_items,
            stock_metadata=MetadataService(authorizer=authorizer, clock=clock, items=stock_items),
            stock_platforms=PlatformService(authorizer=authorizer, clock=clock),
            stock_submissions=SubmissionService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            stock_packages=PackageService(authorizer=authorizer, clock=clock, media_urls=media_urls),
            publications=PublicationService(
                authorizer=authorizer,
                clock=clock,
                media_urls=media_urls,
                has_fresh_mfa=sessions.has_fresh_mfa,
            ),
            post_requests=PostRequestService(authorizer=authorizer, clock=clock),
            posts=PostService(authorizer=authorizer, clock=clock),
            post_metrics=MetricsService(authorizer=authorizer, clock=clock),
            campaigns=CampaignService(authorizer=authorizer, clock=clock),
            brand_voice=BrandVoiceService(authorizer=authorizer, clock=clock),
            campaign_costs=CostService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            finance_expenses=ExpenseService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            finance_proofs=ExpenseProofService(
                authorizer=authorizer, clock=clock, media_urls=media_urls, intake=proof_intake
            ),
            finance_months=MonthService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            finance_reports=FinanceReportService(authorizer=authorizer, clock=clock),
            knowledge=KnowledgeService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            knowledge_search=KnowledgeSearch(authorizer=authorizer, clock=clock),
            integrations=IntegrationService(clock=clock, settings=settings),
            privacy=PrivacyService(authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa),
            system_health=SystemHealthService(clock=clock, settings=settings),
            nightly_checks=NightlyChecks(database=database, clock=clock, keyring=settings.audit_keyring),
            search=SearchService(documents=KnowledgeSearch(authorizer=authorizer, clock=clock)),
            stock_royalties=RoyaltyService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            stock_reports=stock_reports,
            clients=ClientService(authorizer=authorizer, clock=clock),
            client_rate_cards=RateCardService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            client_profiles=ProfileService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            client_quotes=QuoteService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            client_projects=client_projects,
            client_task_links=ClientTaskLinkService(
                authorizer=authorizer, clock=clock, projects=client_projects
            ),
            client_drafts=ClientDraftService(authorizer=authorizer, clock=clock),
            client_videos=ClientVideoService(
                authorizer=authorizer, clock=clock, projects=client_projects, studio=creative_projects
            ),
            client_overrides=OverrideService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            client_previews=PreviewService(authorizer=authorizer, clock=clock, media_urls=media_urls),
            client_files=ProofService(authorizer=authorizer, media_urls=media_urls, intake=proof_intake),
            client_invoices=InvoiceService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            client_payments=PaymentService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            client_receipts=ReceiptService(authorizer=authorizer, clock=clock),
            client_cancellation=CancellationService(
                authorizer=authorizer,
                clock=clock,
                has_fresh_mfa=sessions.has_fresh_mfa,
                projects=client_projects,
            ),
            client_refunds=RefundService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            client_reports=client_reports,
            kopi_settings=KopiSettingsService(authorizer=authorizer, clock=clock),
            kopi_catalog=CatalogService(authorizer=authorizer, clock=clock),
            kopi_customers=CustomerService(authorizer=authorizer, clock=clock),
            kopi_channels=ChannelService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            kopi_prices=PriceService(authorizer=authorizer, clock=clock),
            kopi_recipes=RecipeService(authorizer=authorizer, clock=clock),
            kopi_stock=StockService(authorizer=authorizer, clock=clock),
            kopi_receipts=KopiReceiptService(authorizer=authorizer, clock=clock),
            kopi_receipt_voids=ReceiptVoidService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            kopi_waste=WasteService(authorizer=authorizer, clock=clock),
            kopi_production=ProductionService(authorizer=authorizer, clock=clock),
            kopi_stock_counts=StockCountService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            kopi_menu=MenuService(authorizer=authorizer),
            kopi_orders=OrderService(authorizer=authorizer, clock=clock),
            kopi_discounts=DiscountService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            kopi_payments=KopiPaymentService(authorizer=authorizer, clock=clock),
            kopi_refunds=KopiRefundService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            kopi_cash=CashService(authorizer=authorizer, clock=clock),
            kopi_day_closes=DayCloseService(
                authorizer=authorizer, clock=clock, has_fresh_mfa=sessions.has_fresh_mfa
            ),
            kopi_payouts=PayoutService(authorizer=authorizer, clock=clock),
            kopi_reports=kopi_reports,
            kopi_drafts=KopiDraftService(authorizer=authorizer, clock=clock),
        )

    async def aclose(self) -> None:
        await self.http.aclose()
        await self.redis.aclose()
        await self.database.dispose()


def object_storage(settings: Settings) -> ObjectStorage:
    """The API's storage adapter. It only signs URLs for the public origin (APP_BASE_URL, which the edge
    forwards to storage); the API never connects to storage itself. Fails closed without settings."""
    problems = settings.storage_problems()
    if problems or settings.storage_endpoint_url is None or settings.storage_credentials is None:
        raise ConfigurationError(problems or ["object storage is not configured"])
    return ObjectStorage(
        endpoint_url=settings.storage_endpoint_url,
        public_base_url=settings.app_base_url,
        credentials=settings.storage_credentials,
        region=settings.storage_region,
    )
