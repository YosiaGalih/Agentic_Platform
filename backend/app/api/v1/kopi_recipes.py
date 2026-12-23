"""KOPI BUKA TUTUP recipes (docs/phase-5/DESIGN.md sections 5.1 #3-#4, 7 and 11).

Reading a recipe needs ``kopi.catalog.read`` and changing it ``kopi.catalog.manage``; its cost needs
``kopi.costs.read``. Only a draft is replaced (409 ``RECIPE_LOCKED``); activation answers every problem it
finds in one 409 ``RECIPE_INVALID`` (``details.problems``).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter

from app.api.deps import PrincipalDep, ServicesDep, UowDep
from app.api.v1.kopi_schemas import (
    OptionCostOut,
    OptionDeltaOut,
    OptionGroupOut,
    OptionOut,
    RecipeContentIn,
    RecipeCostLineOut,
    RecipeCostOut,
    RecipeLineOut,
    RecipeListOut,
    RecipeOut,
    RecipeReplace,
    VersionedCommand,
)
from app.domains.kopi.quantities import cost_text, parse_quantity, percent_text, quantity_text, value_text
from app.domains.kopi.recipes import GroupInput, OptionInput, RecipeContent, RecipeCost, RecipeView

router = APIRouter(prefix="/kopi", tags=["kopi"])


def _content(body: RecipeContentIn) -> RecipeContent:
    return RecipeContent(
        lines=tuple((line.item_id, parse_quantity(line.quantity)) for line in body.lines),
        waste_percent=Decimal(body.waste_percent),
        standard_yield=parse_quantity(body.standard_yield) if body.standard_yield is not None else None,
        note=body.note,
        groups=tuple(
            GroupInput(
                code=group.code,
                name=group.name,
                rule=group.rule,
                max_select=group.max_select,
                options=tuple(
                    OptionInput(
                        code=option.code,
                        name=option.name,
                        is_default=option.is_default,
                        deltas=tuple(
                            (delta.item_id, parse_quantity(delta.delta, signed=True))
                            for delta in option.deltas
                        ),
                    )
                    for option in group.options
                ),
            )
            for group in body.groups
        ),
    )


def recipe_out(recipe: RecipeView) -> RecipeOut:
    return RecipeOut(
        id=recipe.id,
        business_unit_id=recipe.business_unit_id,
        purpose=recipe.purpose,
        product_id=recipe.product_id,
        output_item_id=recipe.output_item_id,
        version_number=recipe.version_number,
        status=recipe.status,
        waste_percent=percent_text(recipe.waste_percent),
        standard_yield=quantity_text(recipe.standard_yield) if recipe.standard_yield is not None else None,
        note=recipe.note,
        lines=[
            RecipeLineOut(
                item_id=line.item_id,
                item_code=line.item_code,
                quantity=quantity_text(line.quantity),
                position=line.position,
            )
            for line in recipe.lines
        ],
        groups=[
            OptionGroupOut(
                id=group.id,
                code=group.code,
                name=group.name,
                rule=group.rule,
                max_select=group.max_select,
                position=group.position,
                options=[
                    OptionOut(
                        id=option.id,
                        code=option.code,
                        name=option.name,
                        is_default=option.is_default,
                        position=option.position,
                        deltas=[
                            OptionDeltaOut(
                                item_id=delta.item_id,
                                item_code=delta.item_code,
                                delta=quantity_text(delta.delta),
                            )
                            for delta in option.deltas
                        ],
                    )
                    for option in group.options
                ],
            )
            for group in recipe.groups
        ],
        created_at=recipe.created_at,
        activated_at=recipe.activated_at,
        retired_at=recipe.retired_at,
        updated_at=recipe.updated_at,
        version=recipe.version,
    )


def cost_out(cost: RecipeCost) -> RecipeCostOut:
    return RecipeCostOut(
        recipe_id=cost.recipe_id,
        base_hpp=value_text(cost.base_hpp),
        standard_unit_cost=cost_text(cost.standard_unit_cost)
        if cost.standard_unit_cost is not None
        else None,
        lines=[
            RecipeCostLineOut(
                item_id=line.item_id,
                item_code=line.item_code,
                quantity=quantity_text(line.quantity),
                avg_cost=cost_text(line.avg_cost),
                value=value_text(line.value),
            )
            for line in cost.lines
        ],
        options=[OptionCostOut(code=row.code, hpp_delta=value_text(row.hpp_delta)) for row in cost.options],
    )


@router.get("/products/{product_id}/recipes", response_model=RecipeListOut)
async def list_product_recipes(
    product_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecipeListOut:
    """The versions of a made-to-order product's recipe, newest first."""
    recipes = await services.kopi_recipes.list(uow, principal, product_id=product_id)
    return RecipeListOut(items=[recipe_out(recipe) for recipe in recipes])


@router.post("/products/{product_id}/recipes", status_code=201, response_model=RecipeOut)
async def create_product_recipe(
    product_id: uuid.UUID, body: RecipeContentIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecipeOut:
    """A new draft sale recipe of a ``RACIK`` product, with its option groups."""
    recipe = await services.kopi_recipes.create(uow, principal, product_id=product_id, content=_content(body))
    await uow.commit()
    return recipe_out(recipe)


@router.get("/items/{item_id}/recipes", response_model=RecipeListOut)
async def list_item_recipes(
    item_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecipeListOut:
    """The versions of a produced item's batch recipe, newest first."""
    recipes = await services.kopi_recipes.list(uow, principal, item_id=item_id)
    return RecipeListOut(items=[recipe_out(recipe) for recipe in recipes])


@router.post("/items/{item_id}/recipes", status_code=201, response_model=RecipeOut)
async def create_item_recipe(
    item_id: uuid.UUID, body: RecipeContentIn, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecipeOut:
    """A new draft production recipe of a ``BAHAN_OLAHAN`` item or a ``STOK`` product's finished goods."""
    recipe = await services.kopi_recipes.create(
        uow, principal, output_item_id=item_id, content=_content(body)
    )
    await uow.commit()
    return recipe_out(recipe)


@router.get("/recipes/{recipe_id}", response_model=RecipeOut)
async def get_recipe(
    recipe_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecipeOut:
    return recipe_out(await services.kopi_recipes.get(uow, principal, recipe_id))


@router.put("/recipes/{recipe_id}", response_model=RecipeOut)
async def replace_recipe(
    recipe_id: uuid.UUID, body: RecipeReplace, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecipeOut:
    """Replace a draft's whole content."""
    recipe = await services.kopi_recipes.replace(
        uow, principal, recipe_id, expected_version=body.expected_version, content=_content(body)
    )
    await uow.commit()
    return recipe_out(recipe)


@router.post("/recipes/{recipe_id}/activate", response_model=RecipeOut)
async def activate_recipe(
    recipe_id: uuid.UUID, body: VersionedCommand, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecipeOut:
    """Activate a draft; the active version of the same product or item is retired."""
    recipe = await services.kopi_recipes.activate(
        uow, principal, recipe_id, expected_version=body.expected_version
    )
    await uow.commit()
    return recipe_out(recipe)


@router.get("/recipes/{recipe_id}/cost", response_model=RecipeCostOut)
async def recipe_cost(
    recipe_id: uuid.UUID, principal: PrincipalDep, services: ServicesDep, uow: UowDep
) -> RecipeCostOut:
    """The recipe's HPP now, from the items' moving averages (``kopi.costs.read``)."""
    return cost_out(await services.kopi_recipes.cost(uow, principal, recipe_id))
