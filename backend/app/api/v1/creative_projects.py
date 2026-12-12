"""Creative Studio: projects, the assets each one uses, versioned briefs and storyboards, renders and the
versions they make (docs/phase-2/DESIGN.md sections 5.2, 5.3, 5.5, 5.6 and 12)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Response

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.assets import asset_out, signed_url_out
from app.api.v1.schemas import (
    AssetSelectionIn,
    BriefApprovalOut,
    BriefIn,
    BriefOut,
    BriefPageOut,
    CreativeProjectCreate,
    CreativeProjectOut,
    CreativeProjectPageOut,
    CreativeProjectUpdate,
    ProjectStatusName,
    QaReportOut,
    RenderJobOut,
    RenderPageOut,
    RenderRequestedOut,
    RenderRequestIn,
    SelectedAssetListOut,
    SelectedAssetOut,
    SignedUrlOut,
    StoryboardCreatedOut,
    StoryboardOut,
    StoryboardPageOut,
    UserRef,
    VersionDetailOut,
    VersionInputOut,
    VersionMediaUrlIn,
    VersionOut,
    VersionPageOut,
)
from app.domains.assets.media_urls import UrlPurpose
from app.domains.creative.briefs import BriefContent, BriefView
from app.domains.creative.projects import NewProject, ProjectView, SelectedAsset
from app.domains.creative.renders import RenderView
from app.domains.creative.storyboard import StoryboardSpec
from app.domains.creative.storyboards import StoryboardView
from app.domains.creative.versions import VersionDetail, VersionView

router = APIRouter(prefix="/creative-projects", tags=["creative-projects"])


def project_out(project: ProjectView) -> CreativeProjectOut:
    return CreativeProjectOut(
        id=project.id,
        business_unit_id=project.business_unit_id,
        title=project.title,
        description=project.description,
        status=project.status,
        task_id=project.task_id,
        revision_round=project.revision_round,
        approved_brief_id=project.approved_brief_id,
        approved_version_id=project.approved_version_id,
        output_asset_id=project.output_asset_id,
        created_by=UserRef(id=project.created_by_id, display_name=project.created_by_name),
        created_at=project.created_at,
        updated_at=project.updated_at,
        version=project.version,
    )


def _selected_out(entry: SelectedAsset) -> SelectedAssetOut:
    return SelectedAssetOut(
        asset=asset_out(entry.asset),
        added_by=UserRef(id=entry.added_by_id, display_name=entry.added_by_name),
        added_at=entry.added_at,
    )


def brief_out(brief: BriefView) -> BriefOut:
    content = brief.content
    return BriefOut(
        id=brief.id,
        project_id=brief.project_id,
        version_number=brief.version_number,
        objective=content.objective,
        audience=content.audience,
        key_messages=list(content.key_messages),
        target_duration_seconds=content.target_duration_seconds,
        profile=content.profile,
        style_notes=content.style_notes,
        status=brief.status,
        created_by=UserRef(id=brief.created_by_id, display_name=brief.created_by_name),
        created_by_run_id=brief.created_by_run_id,
        created_at=brief.created_at,
        approved_by=(
            UserRef(id=brief.approved_by_id, display_name=brief.approved_by_name or "")
            if brief.approved_by_id is not None
            else None
        ),
        approved_at=brief.approved_at,
    )


def storyboard_out(storyboard: StoryboardView) -> StoryboardOut:
    return StoryboardOut(
        id=storyboard.id,
        project_id=storyboard.project_id,
        version_number=storyboard.version_number,
        spec=storyboard.spec,
        spec_hash=storyboard.spec_hash,
        profile=storyboard.profile,
        total_duration_seconds=float(storyboard.total_duration_s),
        created_by=UserRef(id=storyboard.created_by_id, display_name=storyboard.created_by_name),
        created_by_run_id=storyboard.created_by_run_id,
        created_at=storyboard.created_at,
    )


def render_out(render: RenderView) -> RenderJobOut:
    return RenderJobOut(
        id=render.id,
        project_id=render.project_id,
        storyboard_id=render.storyboard_id,
        storyboard_version=render.storyboard_version,
        profile=render.profile,
        status=render.status,  # a CHECK constraint holds it to RenderStatusName
        failure_code=render.failure_code,
        qa_report=None if render.qa_report is None else QaReportOut.model_validate(render.qa_report),
        output_version_id=render.output_version_id,
        output_version_number=render.output_version_number,
        requested_by=UserRef(id=render.requested_by_id, display_name=render.requested_by_name),
        created_at=render.created_at,
        started_at=render.started_at,
        finished_at=render.finished_at,
        updated_at=render.updated_at,
    )


def version_out(version: VersionView) -> VersionOut:
    return VersionOut(**_version_fields(version))


def _version_fields(version: VersionView) -> dict[str, Any]:
    return {
        "id": version.id,
        "project_id": version.project_id,
        "asset_id": version.asset_id,
        "version_number": version.version_number,
        "render_id": version.render_id,
        "storyboard_id": version.storyboard_id,
        "storyboard_version": version.storyboard_version,
        "profile": version.profile,
        "size_bytes": version.size_bytes,
        "duration_seconds": None if version.duration_s is None else float(version.duration_s),
        "display_width": version.display_width,
        "display_height": version.display_height,
        "has_audio": version.has_audio,
        "approved": version.approved,
        "latest": version.latest,
        "requested_by": UserRef(id=version.requested_by_id, display_name=version.requested_by_name),
        "created_at": version.created_at,
        "thumbnail": None if version.thumbnail is None else signed_url_out(version.thumbnail),
    }


def version_detail_out(detail: VersionDetail) -> VersionDetailOut:
    return VersionDetailOut(
        **_version_fields(detail.version),
        qa_report=None if detail.qa_report is None else QaReportOut.model_validate(detail.qa_report),
        tool_versions=detail.tool_versions,
        scanner_engine=detail.scanner_engine,
        scanner_signatures=detail.scanner_signatures,
        scanner_signature_date=detail.scanner_signature_date,
        inputs=[
            VersionInputOut(
                asset_id=item.asset_id,
                asset_title=item.asset_title,
                version_id=item.version_id,
                version_number=item.version_number,
                kind=item.kind,  # CHECK constraints hold kind, source and rights to the literals
                source=item.source,
                license_note=item.license_note,
                rights_status=item.rights_status,
                archived=item.archived,
            )
            for item in detail.inputs
        ],
        active_links_to_supersede=detail.active_links_to_supersede,
    )


# ---------------------------------------------------------------------- projects
@router.get("", response_model=CreativeProjectPageOut)
async def list_projects(
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    business_unit_id: uuid.UUID | None = None,
    status: ProjectStatusName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> CreativeProjectPageOut:
    page = await services.creative_projects.list(
        uow, principal, business_unit_id=business_unit_id, status=status, limit=limit, cursor=cursor
    )
    return CreativeProjectPageOut(items=[project_out(p) for p in page.items], next_cursor=page.next_cursor)


@router.post("", status_code=201, response_model=CreativeProjectOut)
async def create_project(
    body: CreativeProjectCreate, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CreativeProjectOut:
    project = await services.creative_projects.create(
        uow,
        principal,
        NewProject(
            business_unit_id=body.business_unit_id,
            title=body.title,
            description=body.description,
            task_id=body.task_id,
        ),
    )
    await uow.commit()
    return project_out(project)


@router.get("/{project_id}", response_model=CreativeProjectOut)
async def get_project(
    project_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> CreativeProjectOut:
    return project_out(await services.creative_projects.get(uow, principal, project_id))


@router.patch("/{project_id}", response_model=CreativeProjectOut)
async def update_project(
    project_id: uuid.UUID,
    body: CreativeProjectUpdate,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> CreativeProjectOut:
    fields = body.model_fields_set - {"expected_version"}
    project = await services.creative_projects.update(
        uow,
        principal,
        project_id,
        expected_version=body.expected_version,
        changes={name: getattr(body, name) for name in fields},
    )
    await uow.commit()
    return project_out(project)


# ---------------------------------------------------------------------- asset selection
@router.get("/{project_id}/assets", response_model=SelectedAssetListOut)
async def list_project_assets(
    project_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> SelectedAssetListOut:
    entries = await services.creative_projects.list_assets(uow, principal, project_id)
    return SelectedAssetListOut(items=[_selected_out(entry) for entry in entries])


@router.post(
    "/{project_id}/assets",
    status_code=201,
    response_model=SelectedAssetOut,
    responses={200: {"model": SelectedAssetOut, "description": "The asset was already selected."}},
)
async def select_project_asset(
    project_id: uuid.UUID,
    body: AssetSelectionIn,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> SelectedAssetOut:
    selection = await services.creative_projects.select_asset(uow, principal, project_id, body.asset_id)
    await uow.commit()
    if not selection.created:
        response.status_code = 200
    return _selected_out(selection.entry)


@router.delete("/{project_id}/assets/{asset_id}", status_code=204, response_class=Response)
async def remove_project_asset(
    project_id: uuid.UUID, asset_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> Response:
    await services.creative_projects.remove_asset(uow, principal, project_id, asset_id)
    await uow.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------------- briefs
@router.get("/{project_id}/briefs", response_model=BriefPageOut)
async def list_briefs(
    project_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> BriefPageOut:
    page = await services.creative_briefs.list(uow, principal, project_id, limit=limit, cursor=cursor)
    return BriefPageOut(items=[brief_out(b) for b in page.items], next_cursor=page.next_cursor)


@router.post("/{project_id}/briefs", status_code=201, response_model=BriefOut)
async def create_brief(
    project_id: uuid.UUID, body: BriefIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> BriefOut:
    brief = await services.creative_briefs.create_version(
        uow,
        principal,
        project_id,
        BriefContent(
            objective=body.objective,
            audience=body.audience,
            key_messages=tuple(body.key_messages),
            target_duration_seconds=body.target_duration_seconds,
            profile=body.profile,
            style_notes=body.style_notes,
        ),
    )
    await uow.commit()
    return brief_out(brief)


@router.post("/{project_id}/briefs/{brief_id}/approve", response_model=BriefApprovalOut)
async def approve_brief(
    project_id: uuid.UUID, brief_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> BriefApprovalOut:
    approval = await services.creative_briefs.approve(uow, principal, project_id, brief_id)
    await uow.commit()
    return BriefApprovalOut(brief=brief_out(approval.brief), project=project_out(approval.project))


# ---------------------------------------------------------------------- storyboards
@router.get("/{project_id}/storyboards", response_model=StoryboardPageOut)
async def list_storyboards(
    project_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> StoryboardPageOut:
    page = await services.creative_storyboards.list(uow, principal, project_id, limit=limit, cursor=cursor)
    return StoryboardPageOut(items=[storyboard_out(s) for s in page.items], next_cursor=page.next_cursor)


@router.post("/{project_id}/storyboards", status_code=201, response_model=StoryboardCreatedOut)
async def create_storyboard(
    project_id: uuid.UUID, body: StoryboardSpec, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> StoryboardCreatedOut:
    """A new storyboard version. A timeline that does not fit the project's assets or the render limits is
    a 409 ``STORYBOARD_INVALID`` whose ``field_errors`` name each problem (``scenes.2.out_s``)."""
    created = await services.creative_storyboards.create(uow, principal, project_id, body)
    await uow.commit()
    return StoryboardCreatedOut(
        storyboard=storyboard_out(created.storyboard), project=project_out(created.project)
    )


@router.get("/{project_id}/storyboards/{storyboard_id}", response_model=StoryboardOut)
async def get_storyboard(
    project_id: uuid.UUID,
    storyboard_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> StoryboardOut:
    return storyboard_out(await services.creative_storyboards.get(uow, principal, project_id, storyboard_id))


# ---------------------------------------------------------------------- renders
@router.get("/{project_id}/renders", response_model=RenderPageOut)
async def list_renders(
    project_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> RenderPageOut:
    page = await services.creative_renders.list(uow, principal, project_id, limit=limit, cursor=cursor)
    return RenderPageOut(items=[render_out(r) for r in page.items], next_cursor=page.next_cursor)


@router.post("/{project_id}/renders", status_code=202, response_model=RenderRequestedOut)
async def request_render(
    project_id: uuid.UUID,
    body: RenderRequestIn,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)],
) -> RenderRequestedOut:
    """Queue a render of a storyboard version; the media worker makes it. One render at a time per project
    (409 ``RENDER_ALREADY_ACTIVE``). The storyboard is checked again against the project's assets as they are
    now (409 ``STORYBOARD_INVALID`` with ``field_errors``). A retry with the same ``Idempotency-Key`` returns
    the same render (header ``Idempotent-Replayed: true``)."""
    requested = await services.creative_renders.request(
        uow, principal, project_id, body.storyboard_id, idempotency_key
    )
    await uow.commit()
    if requested.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return RenderRequestedOut(render=render_out(requested.render), project=project_out(requested.project))


@router.get("/{project_id}/renders/{render_id}", response_model=RenderJobOut)
async def get_render(
    project_id: uuid.UUID, render_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RenderJobOut:
    return render_out(await services.creative_renders.get(uow, principal, project_id, render_id))


# ---------------------------------------------------------------------- versions
@router.get("/{project_id}/versions", response_model=VersionPageOut)
async def list_versions(
    project_id: uuid.UUID,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> VersionPageOut:
    """The versions of the project's output, newest first: one per successful render."""
    page = await services.creative_versions.list(uow, principal, project_id, limit=limit, cursor=cursor)
    return VersionPageOut(items=[version_out(v) for v in page.items], next_cursor=page.next_cursor)


@router.get("/{project_id}/versions/{version_id}", response_model=VersionDetailOut)
async def get_version(
    project_id: uuid.UUID, version_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> VersionDetailOut:
    """A version with its QA report and the inputs it used, each with its asset's rights status now (needs
    ``assets.read`` too)."""
    return version_detail_out(await services.creative_versions.get(uow, principal, project_id, version_id))


@router.post("/{project_id}/versions/{version_id}/media-url", response_model=SignedUrlOut)
async def version_media_url(
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    body: VersionMediaUrlIn,
    principal: PrincipalDep,
    services: ServicesDep,
    uow: UowDep,
) -> SignedUrlOut:
    """A 5-minute URL for the version's video, to play (PLAY) or save (DOWNLOAD). Counts towards the hourly
    quota of full-resolution URLs (429 with ``Retry-After``) and is audited."""
    signed = await services.creative_versions.media_url(
        uow, principal, project_id, version_id, UrlPurpose(body.purpose)
    )
    await uow.commit()  # the audit event of the issued URL
    return signed_url_out(signed)
