"""Creative Studio: projects, the assets each one uses, and versioned briefs (docs/phase-2/DESIGN.md sections
5.2, 5.5 and 12)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.assets import asset_out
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
    SelectedAssetListOut,
    SelectedAssetOut,
    StoryboardCreatedOut,
    StoryboardOut,
    StoryboardPageOut,
    UserRef,
)
from app.domains.creative.briefs import BriefContent, BriefView
from app.domains.creative.projects import NewProject, ProjectView, SelectedAsset
from app.domains.creative.storyboard import StoryboardSpec
from app.domains.creative.storyboards import StoryboardView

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
