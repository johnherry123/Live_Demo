from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..core.tts_normalizer import build_5_scripts
from ..models import ProductCreateInput, ProductItem

router = APIRouter(prefix="/api/products", tags=["products"])


@router.get("", response_model=list[ProductItem])
def list_products(request: Request, shop_id: str | None = None) -> list[ProductItem]:
    return request.app.state.db.list_products(shop_id)


@router.post("", response_model=ProductItem)
def create_product(payload: ProductCreateInput, request: Request) -> ProductItem:
    db = request.app.state.db
    if not db.get_shop(payload.shop_id):
        raise HTTPException(status_code=404, detail="Shop không tồn tại")
    return db.upsert_product(payload)


@router.put("/{product_id}", response_model=ProductItem)
def update_product(product_id: str, payload: ProductCreateInput, request: Request) -> ProductItem:
    db = request.app.state.db
    if not db.get_product(product_id):
        raise HTTPException(status_code=404, detail="Sản phẩm không tồn tại")
    return db.upsert_product(payload, product_id=product_id)


@router.delete("/{product_id}")
def delete_product(product_id: str, request: Request) -> dict[str, bool]:
    ok = request.app.state.db.delete_product(product_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Sản phẩm không tồn tại")
    return {"deleted": True}


@router.post("/{product_id}/generate-scripts", response_model=ProductItem)
def generate_scripts(product_id: str, request: Request) -> ProductItem:
    db = request.app.state.db
    prod = db.get_product(product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="Sản phẩm không tồn tại")
    shop = db.get_shop(prod.shop_id)
    region = shop.region if shop else "VN"
    payload = ProductCreateInput(
        shop_id=prod.shop_id,
        pin_index=prod.pin_index,
        sku_code=prod.sku_code,
        name=prod.name,
        price_vnd=prod.price_vnd,
        original_price_vnd=prod.original_price_vnd,
        aliases=prod.aliases,
        image_path=prod.image_path,
        broll_video_path=prod.broll_video_path,
        variants=prod.variants,
        size_rules=prod.size_rules,
        size_tie_break=prod.size_tie_break,
        scripts=build_5_scripts(prod, region=region),
    )
    return db.upsert_product(payload, product_id=product_id)
