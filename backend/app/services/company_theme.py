import re
from typing import Optional
from reportlab.lib import colors
from sqlalchemy.orm import Session

from app.core.cache import reference_data_cache
from app.db.session import SessionLocal
from app.models.company import CompanyMasterDetails

DEFAULT_THEME_HEX = "#00cba0"
_HEX_RE = re.compile(r"^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")


def normalize_hex_color(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    trimmed = str(value).strip()
    if not _HEX_RE.match(trimmed):
        return None
    if len(trimmed) == 4:
        trimmed = "#" + "".join(ch * 2 for ch in trimmed[1:])
    return trimmed.lower()


_LAST_KNOWN_THEME: dict[str, str] = {}


def get_company_theme_hex(db: Optional[Session] = None, company_name: str = "Nexus") -> Optional[str]:
    cache_key = f"master:company:theme:{company_name.lower()}"
    cached = reference_data_cache.get(cache_key)
    if cached is not None:
        return cached or None

    own_session = db is None
    session = SessionLocal() if own_session else db
    try:
        company = (
            session.query(CompanyMasterDetails)
            .filter(CompanyMasterDetails.company_name.ilike(company_name))
            .first()
        )
        hex_val = normalize_hex_color(company.hex_color_code) if company else None

        if not hex_val:
            company_like = (
                session.query(CompanyMasterDetails)
                .filter(
                    CompanyMasterDetails.company_name.ilike(f"%{company_name}%"),
                    CompanyMasterDetails.hex_color_code.isnot(None),
                )
                .order_by(CompanyMasterDetails.company_id.asc())
                .first()
            )
            if company_like:
                hex_val = normalize_hex_color(company_like.hex_color_code)

        if not hex_val:
            any_colored = (
                session.query(CompanyMasterDetails)
                .filter(CompanyMasterDetails.hex_color_code.isnot(None))
                .order_by(CompanyMasterDetails.company_id.asc())
                .all()
            )
            for row in any_colored:
                norm = normalize_hex_color(row.hex_color_code)
                if norm:
                    hex_val = norm
                    break

        resolved = hex_val or ""
        reference_data_cache.set(cache_key, resolved, ttl=60.0)
        if resolved:
            _LAST_KNOWN_THEME[cache_key] = resolved
        else:
            _LAST_KNOWN_THEME.pop(cache_key, None)
        return resolved or None
    except Exception:
        # Short backoff cache (15s) on DB error so multi-page PDF generation never retries 18+ times
        fallback = _LAST_KNOWN_THEME.get(cache_key) or ""
        reference_data_cache.set(cache_key, fallback, ttl=15.0)
        return fallback or None
    finally:
        if own_session:
            session.close()


def get_pdf_header_color(default_color: colors.Color, db: Optional[Session] = None, company_name: str = "Nexus") -> colors.Color:
    theme_hex = get_company_theme_hex(db=db, company_name=company_name)
    if theme_hex:
        try:
            return colors.HexColor(theme_hex)
        except Exception:
            return default_color
    return default_color
