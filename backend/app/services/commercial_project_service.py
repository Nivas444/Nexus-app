import csv



import io



import re



import random



from datetime import datetime, date



from decimal import Decimal



from typing import List, Dict, Any, Optional, Set, Tuple







import openpyxl



from fastapi import HTTPException, status



from sqlalchemy.orm import Session







from sqlalchemy import func, or_







from app.models.commercial_project import TelecomProject, TelecomIndusPo, ProjectExpense, ProjectMaterial, IndusProjectInfra



from app.schemas.commercial_project import (



    CommercialProjectItem,



    CommercialProjectListResponse,



    CommercialBulkUploadResponse,



    CommercialPoToBeOpenItem,



    CommercialPoToBeOpenListResponse,



    SavePmProjectDetailsRequest,



    SavePmProjectDetailsResponse



)











def _normalize_header(header: Any) -> str:



    """Normalize column header for robust matching."""



    if header is None:



        return ""



    return re.sub(r'[^a-zA-Z0-9]', '', str(header)).lower()











def _parse_date(value: Any) -> Optional[date]:



    """Parse Excel date values (date, datetime, or date string)."""



    if value is None:



        return None



    if isinstance(value, datetime):



        return value.date()



    if isinstance(value, date):



        return value



    val_str = str(value).strip()



    if not val_str:



        return None







    # Try common date formats



    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y", "%m/%d/%Y", "%d.%m.%Y"):



        try:



            return datetime.strptime(val_str, fmt).date()



        except ValueError:



            continue



    return None











def _parse_numeric(value: Any, default: Decimal = Decimal("0")) -> Decimal:



    """Parse numeric values (int, float, decimal, or numeric string)."""



    if value is None:



        return default



    if isinstance(value, (int, float, Decimal)):



        return Decimal(str(value))



    val_str = str(value).strip().replace(",", "").replace("%", "")



    if not val_str:



        return default



    try:



        return Decimal(val_str)



    except Exception:



        return default











class CommercialProjectService:



    def __init__(self, db: Session):



        self.db = db







    def _map_project_to_item(self, p: TelecomProject, today: Optional[date] = None) -> CommercialProjectItem:



        if today is None:



            today = date.today()







        date_str = ""



        if p.po_date:



            date_str = p.po_date.strftime("%d/%m/%Y")



        elif p.created_at:



            date_str = p.created_at.strftime("%d/%m/%Y")







        # Calculate ageing dynamically:
        # For New / Pending projects (New Project page), calculate from PO Date to current date (today).
        # For completed/downstream projects, preserve completion_date ageing.
        status_low = str(p.project_status or "").strip().lower()
        is_new_proj = (not status_low) or (status_low in ("new", "pending"))

        if is_new_proj:
            po_start = p.po_date or (p.created_at.date() if isinstance(p.created_at, datetime) else p.created_at)
            if isinstance(po_start, datetime):
                po_start = po_start.date()
            if po_start:
                ageing_days = max(0, (today - po_start).days)
                ageing_str = f"{ageing_days} Days"
            else:
                ageing_str = "0 Days"
        else:
            end_date = p.completion_date
            if end_date:
                if isinstance(end_date, datetime):
                    end_date = end_date.date()
                days_diff = (today - end_date).days
                ageing_days = max(0, days_diff)
                ageing_str = f"{ageing_days} Days"
            else:
                ageing_str = "0 Days"







        def format_metric(val: Any, unit: str) -> str:

            if val is None or val == "":

                return ""

            try:

                num = float(val)

                num_str = f"{int(num)}" if num.is_integer() else f"{num}"

                return f"{num_str}{unit}"

            except Exception:

                return f"{val}{unit}"



        def is_truthy(val: Any) -> bool:



            if val is None:



                return False



            s = str(val).strip().lower()



            return s not in ["", "false", "0", "no", "none", "null"]







        return CommercialProjectItem(



            id=f"prj-{p.project_id}",



            customerName=p.customer_name or "",



            date=date_str,



            poNo=p.po_no or "",



            projectId=p.project_code or f"PRJ-{p.project_id}",



            siteId=p.site_id or "",



            siteName=p.site_name or "",



            projectType=p.project_type or "",



            subProjectType=p.sub_project_type or "",



            poType=(p.po_type or "") if is_new_proj else (p.po_type or "Opex"),



            poRevNo=str(p.po_revision_number).strip() if p.po_revision_number is not None and str(p.po_revision_number).strip() != "" else "0",



            poAmount=float(p.po_amount) if p.po_amount is not None else 0.0,



            ageing=ageing_str,



            task=p.current_task or "",



            raBill=bool(p.ra_bill),



            selected=False,



            completionDate=p.completion_date.strftime("%d/%m/%Y") if p.completion_date else None,



            projectStatus=p.project_status,



            status=p.project_status,



            towerType=p.tower_type or "",



            towerHeight=format_metric(p.tower_height, "m"),



            sbc=format_metric(p.sbc, " t/m2"),



            windSpeed=format_metric(p.wind_speed, " m/s"),



            planningBoq=p.planning_boq or "",
            upgradationType=p.upgradation_type or "",



            siteSurvey=bool(p.site_survey),



            tspMaterials=bool(p.tsp_materials),



            qualityAudit=bool(p.quality_audit),



            stn=(p.stn_status or f"STN-{1000 + (p.project_id % 9000)}") if bool(p.stn) else "",



            isStn=bool(p.stn),



            civilWorks=bool(p.civil_works),



            ptw=bool(p.ptw),



            srn=(p.srn_status or f"SRN-{1000 + (p.project_id % 9000)}") if bool(p.srn) else "",



            isSrn=bool(p.srn),



            electricalWorks=bool(p.electrical_works),



            additionalApproval=bool(p.additional_approval or getattr(p, "additional_approve", False)),



            additionalApprove=bool(p.additional_approval or getattr(p, "additional_approve", False)),



            cam=(p.cam_status or f"CAM-{100 + (p.project_id % 900)}") if bool(p.cam) else "",



            isCam=bool(p.cam),



            poleMounts=bool(p.pole_mounts),



            serviceContract=bool(p.service_contract),



            supportRequired=p.support_required or "",



            pendingWith=p.pending_with or "",



            materials="Dispatched" if is_truthy(p.tsp_materials) else "Pending"



        )







    def get_projects_list(self) -> CommercialProjectListResponse:



        """



        Fetch real project records from `telecom_project` in `Nexus_Project DB`.



        """



        projects = self.db.query(TelecomProject).order_by(TelecomProject.project_id.desc()).all()

        # Enrich with respective District, Town, and authoritative Customer Name
        # Priority for Customer Name: PO starting digits (`customer.po_stating_3_digits`) -> stored `customer_name` -> Master Site fallback
        site_loc_by_code: Dict[str, Tuple[str, str]] = {}
        site_loc_by_name: Dict[str, Tuple[str, str]] = {}
        site_name_from_master_by_code: Dict[str, str] = {}
        site_cust_by_code: Dict[str, List[str]] = {}
        site_cust_by_name: Dict[str, List[str]] = {}
        po_prefix_customers: List[Tuple[str, str]] = []
        if projects:
            try:
                from sqlalchemy import text
                prefix_rows = self.db.execute(text(
                    """
                    SELECT TRIM(po_stating_3_digits) AS pref, TRIM(customer_name) AS cname
                    FROM customer
                    WHERE COALESCE(TRIM(po_stating_3_digits), '') <> ''
                      AND COALESCE(TRIM(customer_name), '') <> ''
                    """
                )).fetchall()
                po_prefix_customers = sorted(
                    [(str(pr[0]).strip(), str(pr[1]).strip()) for pr in prefix_rows if pr[0] and pr[1]],
                    key=lambda x: len(x[0]),
                    reverse=True,
                )
                site_rows = self.db.execute(text(
                    """
                    SELECT s.site_code, s.site_name, s.district, s.town,
                           COALESCE(NULLIF(TRIM(c.customer_name), ''), s.customer_name) AS resolved_customer
                    FROM indus_site_details s
                    LEFT JOIN customer c ON c.customer_id = s.customer_id
                    ORDER BY s.site_id ASC
                    """
                )).fetchall()
                for s_code, s_name, s_dist, s_town, s_cust in site_rows:
                    dist_val = str(s_dist or "").strip()
                    town_val = str(s_town or "").strip()
                    cust_val = str(s_cust or "").strip()
                    if s_code and str(s_code).strip():
                        ck = str(s_code).strip().lower()
                        site_loc_by_code[ck] = (dist_val, town_val)
                        if s_name and str(s_name).strip():
                            site_name_from_master_by_code.setdefault(ck, str(s_name).strip())
                        if cust_val:
                            site_cust_by_code.setdefault(ck, [])
                            if cust_val not in site_cust_by_code[ck]:
                                site_cust_by_code[ck].append(cust_val)
                    if s_name and str(s_name).strip():
                        nk = str(s_name).strip().lower()
                        site_loc_by_name[nk] = (dist_val, town_val)
                        if cust_val:
                            site_cust_by_name.setdefault(nk, [])
                            if cust_val not in site_cust_by_name[nk]:
                                site_cust_by_name[nk].append(cust_val)
            except Exception:
                pass

        # Enrich STN, SRN statuses from indus_project_infra and Materials status from project_materials
        stn_by_po_site: Dict[Tuple[str, str], List[str]] = {}
        stn_by_po: Dict[str, List[str]] = {}
        stn_by_site: Dict[str, List[str]] = {}
        srn_by_po_site: Dict[Tuple[str, str], List[str]] = {}
        srn_by_po: Dict[str, List[str]] = {}
        srn_by_site: Dict[str, List[str]] = {}
        try:
            infra_rows = self.db.query(
                IndusProjectInfra.po_no,
                IndusProjectInfra.site_id,
                IndusProjectInfra.document_type,
                IndusProjectInfra.status,
                IndusProjectInfra.boq_number,
                IndusProjectInfra.boq_date,
            ).all()
            for r_po, r_sid, r_dtype, r_st, r_boq_no, r_boq_dt in infra_rows:
                dtype = str(r_dtype or "").strip().upper()
                if dtype not in ("STN", "SRN"):
                    continue
                has_no_boq = (not r_boq_no or not str(r_boq_no).strip()) and not r_boq_dt
                if has_no_boq:
                    st_val = r_st if r_st in ("BOQ Pending", "BOQ Request Pending") else "BOQ Request Pending"
                else:
                    st_val = r_st or ("Document Pending" if dtype == "SRN" else "Dispatch Request Pending")
                if st_val == "Dispatch Pending":
                    st_val = "Dispatch Planned"
                pk = str(r_po or "").strip().lower()
                sk = str(r_sid or "").strip().lower()
                if dtype == "STN":
                    if pk and sk:
                        stn_by_po_site.setdefault((pk, sk), []).append(st_val)
                    if pk:
                        stn_by_po.setdefault(pk, []).append(st_val)
                    if sk:
                        stn_by_site.setdefault(sk, []).append(st_val)
                else:
                    if pk and sk:
                        srn_by_po_site.setdefault((pk, sk), []).append(st_val)
                    if pk:
                        srn_by_po.setdefault(pk, []).append(st_val)
                    if sk:
                        srn_by_site.setdefault(sk, []).append(st_val)
        except Exception:
            pass

        site_name_by_id: Dict[str, str] = {}
        for p in projects:
            sk_map = str(p.site_id or "").strip().lower()
            sn_map = str(p.site_name or "").strip().lower()
            if sk_map and sn_map:
                site_name_by_id[sk_map] = sn_map

        mat_by_po_site: Dict[Tuple[str, str], List[Any]] = {}
        mat_by_po: Dict[str, List[Any]] = {}
        mat_by_site: Dict[str, List[Any]] = {}
        mat_by_site_name: Dict[str, List[Any]] = {}
        try:
            mat_rows = self.db.query(
                ProjectMaterial.po_no,
                ProjectMaterial.site_id,
                ProjectMaterial.request_qty,
                ProjectMaterial.approved_qty,
                ProjectMaterial.dispatched_qty,
                ProjectMaterial.received_qty,
                ProjectMaterial.min_number,
                ProjectMaterial.mr_number,
                ProjectMaterial.min_received_by,
                ProjectMaterial.min_status,
            ).all()
            for mr in mat_rows:
                pk = str(mr[0] or "").strip().lower()
                sk = str(mr[1] or "").strip().lower()
                sn = site_name_by_id.get(sk, "")
                if pk and sk:
                    mat_by_po_site.setdefault((pk, sk), []).append(mr)
                if pk:
                    mat_by_po.setdefault(pk, []).append(mr)
                if sk:
                    mat_by_site.setdefault(sk, []).append(mr)
                if sn:
                    mat_by_site_name.setdefault(sn, []).append(mr)
        except Exception:
            pass

        def _norm_cust(val: str) -> str:
            return re.sub(r"[^a-z0-9]", "", str(val or "").lower())

        # Check GBPA `materials_enabled` & `infra_enabled` (STN/SRN) toggles for all PO items per site/PO
        gbpa_mat_codes_by_cust: Dict[str, set] = {}
        gbpa_mat_codes_any: set = set()
        gbpa_mat_descs_by_cust: Dict[str, set] = {}
        gbpa_mat_descs_any: set = set()
        gbpa_infra_codes_by_cust: Dict[str, set] = {}
        gbpa_infra_codes_any: set = set()
        gbpa_infra_descs_by_cust: Dict[str, set] = {}
        gbpa_infra_descs_any: set = set()
        po_items_by_po_site: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
        po_items_by_po: Dict[str, List[Tuple[str, str]]] = {}
        po_items_by_site: Dict[str, List[Tuple[str, str]]] = {}
        try:
            from sqlalchemy import text
            gbpa_rows = self.db.execute(text(
                """
                SELECT COALESCE(NULLIF(TRIM(c.customer_name), ''), TRIM(g.customer_name)) AS cname,
                       LOWER(TRIM(COALESCE(g.item_code, ''))) AS ic,
                       LOWER(TRIM(COALESCE(g.item_name, ''))) AS iname,
                       LOWER(TRIM(COALESCE(g.item_description, ''))) AS idesc,
                       COALESCE(g.materials_enabled, FALSE) AS mat_on,
                       COALESCE(g.infra_enabled, FALSE) AS inf_on,
                       UPPER(TRIM(COALESCE(g.infra_type, ''))) AS inf_type
                FROM indus_customer_gbpa g
                LEFT JOIN customer c ON c.customer_id = g.customer_id
                WHERE g.materials_enabled IS TRUE OR g.infra_enabled IS TRUE
                """
            )).fetchall()
            for g_cname, g_ic, g_iname, g_idesc, g_mat_on, g_inf_on, g_inf_type in gbpa_rows:
                ck = _norm_cust(g_cname)
                if g_mat_on:
                    if g_ic:
                        gbpa_mat_codes_any.add(g_ic)
                        if ck:
                            gbpa_mat_codes_by_cust.setdefault(ck, set()).add(g_ic)
                    for dval in (g_iname, g_idesc):
                        if dval:
                            gbpa_mat_descs_any.add(dval)
                            if ck:
                                gbpa_mat_descs_by_cust.setdefault(ck, set()).add(dval)
                if g_inf_on and g_inf_type in ("STN", "SRN"):
                    if g_ic:
                        gbpa_infra_codes_any.add(g_ic)
                        if ck:
                            gbpa_infra_codes_by_cust.setdefault(ck, set()).add(g_ic)
                    for dval in (g_iname, g_idesc):
                        if dval:
                            gbpa_infra_descs_any.add(dval)
                            if ck:
                                gbpa_infra_descs_by_cust.setdefault(ck, set()).add(dval)

            po_rows_for_mat = self.db.execute(text(
                """
                SELECT LOWER(TRIM(COALESCE(po_no, ''))) AS pk,
                       LOWER(TRIM(COALESCE(site_id, ''))) AS sk,
                       LOWER(TRIM(COALESCE(item_code, ''))) AS ic,
                       LOWER(TRIM(COALESCE(item_description, ''))) AS idesc
                FROM telecom_indus_po
                WHERE COALESCE(TRIM(po_no), '') <> ''
                """
            )).fetchall()
            for r_pk, r_sk, r_ic, r_idesc in po_rows_for_mat:
                pair_val = (r_ic or "", r_idesc or "")
                if r_pk and r_sk:
                    po_items_by_po_site.setdefault((r_pk, r_sk), []).append(pair_val)
                if r_pk:
                    po_items_by_po.setdefault(r_pk, []).append(pair_val)
                if r_sk:
                    po_items_by_site.setdefault(r_sk, []).append(pair_val)
        except Exception:
            pass

        def _site_has_gbpa_materials_enabled(pk: str, sk: str, cust_name: str) -> bool:
            po_list = (
                po_items_by_po_site.get((pk, sk))
                or (po_items_by_site.get(sk) if sk else None)
                or (po_items_by_po.get(pk) if pk else None)
                or []
            )
            if not po_list:
                return False
            ck = _norm_cust(cust_name)
            cust_codes = gbpa_mat_codes_by_cust.get(ck) if ck else None
            cust_descs = gbpa_mat_descs_by_cust.get(ck) if ck else None
            # Prefer customer-isolated GBPA set when available for this customer
            codes_to_check = cust_codes if cust_codes is not None else gbpa_mat_codes_any
            descs_to_check = cust_descs if cust_descs is not None else gbpa_mat_descs_any
            for ic, idesc in po_list:
                if ic and ic in codes_to_check:
                    return True
                if not ic and idesc and idesc in descs_to_check:
                    return True
            return False

        def _site_has_gbpa_stn_srn(pk: str, sk: str, cust_name: str) -> bool:
            po_list = (
                po_items_by_po_site.get((pk, sk))
                or (po_items_by_site.get(sk) if sk else None)
                or (po_items_by_po.get(pk) if pk else None)
                or []
            )
            if not po_list:
                return False
            ck = _norm_cust(cust_name)
            cust_codes = gbpa_infra_codes_by_cust.get(ck) if ck else None
            cust_descs = gbpa_infra_descs_by_cust.get(ck) if ck else None
            codes_to_check = cust_codes if cust_codes is not None else gbpa_infra_codes_any
            descs_to_check = cust_descs if cust_descs is not None else gbpa_infra_descs_any
            for ic, idesc in po_list:
                if ic and ic in codes_to_check:
                    return True
                if not ic and idesc and idesc in descs_to_check:
                    return True
            return False

        # Load `MIR To Be Raise` task assignments from `task` table per site/PO/project
        mir_task_by_po_site: set = set()
        mir_task_by_site: set = set()
        mir_task_by_po: set = set()
        mir_task_by_pid: set = set()
        try:
            from sqlalchemy import text
            task_rows = self.db.execute(text(
                """
                SELECT LOWER(TRIM(COALESCE(po_no, ''))) AS pk,
                       LOWER(TRIM(COALESCE(site_id, ''))) AS sk,
                       LOWER(TRIM(COALESCE(project_id, ''))) AS pidk
                FROM task
                WHERE LOWER(TRIM(COALESCE(task_name, ''))) LIKE '%mir to be raise%'
                """
            )).fetchall()
            for t_pk, t_sk, t_pid in task_rows:
                if t_pk and t_sk:
                    mir_task_by_po_site.add((t_pk, t_sk))
                if t_sk:
                    mir_task_by_site.add(t_sk)
                if t_pk:
                    mir_task_by_po.add(t_pk)
                if t_pid:
                    mir_task_by_pid.add(t_pid)
        except Exception:
            pass

        def _derive_mat_status(rows_list: List[Any], has_gbpa_mat: bool, has_mir_task: bool) -> str:
            if rows_list:
                min_statuses = [
                    str(m[9] or "").strip().lower()
                    for m in rows_list
                    if len(m) > 9 and str(m[9] or "").strip()
                ]
                # Stage 6: Received
                if any(st in ("received", "delivered", "completed") for st in min_statuses) or any(
                    (float(m[5] or 0) > 0) or (m[8] and str(m[8]).strip()) for m in rows_list
                ):
                    return "Received"
                # Stage 5: In-Transit
                if any(
                    st in (
                        "in-transit", "in transit", "dispatched",
                        "to be receive", "to be received", "goods to be delivered"
                    )
                    for st in min_statuses
                ) or any((float(m[4] or 0) > 0) or (m[6] and str(m[6]).strip()) for m in rows_list):
                    return "In-Transit"
                # Stage 4: Sent from PM Materials page to WH MIN (To Be Prepare / To Be Dispatch / Ready to Dispatch) -> Dispatch Pending
                if min_statuses:
                    return "Dispatch Pending"
                # Stage 3: Rows entered in Materials page of Project Login -> MIR Approval Pending
                return "MIR Approval Pending"
            # Stage 2: Task `MIR To Be Raise` assigned in Task tab
            if has_mir_task:
                return "MIR To Be Raise"
            # Stage 1: Initial (items have GBPA materials_enabled=True) -> MIR Request Pending
            if has_gbpa_mat:
                return "MIR Request Pending"
            return "Not Required"

        today = date.today()

        # Bulk-load Master Upgradation Type from `indus_customer_project_type`
        upg_by_cust_pt_sub: Dict[Tuple[str, str, str], str] = {}
        upg_by_cust_sub: Dict[Tuple[str, str], str] = {}
        upg_by_pt_sub: Dict[Tuple[str, str], str] = {}
        upg_by_sub: Dict[str, str] = {}
        try:
            from sqlalchemy import text
            upg_rows = self.db.execute(text(
                """
                SELECT COALESCE(NULLIF(TRIM(c.customer_name), ''), TRIM(pt.customer_name)) AS cname,
                       TRIM(COALESCE(pt.project_type, '')) AS ptype,
                       TRIM(COALESCE(pt.sub_project_type, '')) AS sptype,
                       TRIM(COALESCE(pt.upgradation_type, '')) AS utype
                FROM indus_customer_project_type pt
                LEFT JOIN customer c ON c.customer_id = pt.customer_id
                WHERE COALESCE(TRIM(pt.upgradation_type), '') <> ''
                """
            )).fetchall()
            for u_cname, u_pt, u_spt, u_val in upg_rows:
                ck = _norm_cust(u_cname)
                ptk = _norm_cust(u_pt)
                sptk = _norm_cust(u_spt)
                if ck and ptk and sptk:
                    upg_by_cust_pt_sub.setdefault((ck, ptk, sptk), u_val)
                if ck and sptk:
                    upg_by_cust_sub.setdefault((ck, sptk), u_val)
                if ptk and sptk:
                    upg_by_pt_sub.setdefault((ptk, sptk), u_val)
                if sptk:
                    upg_by_sub.setdefault(sptk, u_val)
        except Exception:
            pass

        # Bulk-load total JMS qty per (po_no, site_id) and site_id from `telecom_indus_po`
        jms_qty_by_po_site: Dict[Tuple[str, str], float] = {}
        jms_qty_by_site: Dict[str, float] = {}
        try:
            jms_rows = self.db.query(
                TelecomIndusPo.po_no,
                TelecomIndusPo.site_id,
                TelecomIndusPo.jms_qty,
            ).all()
            for j_po, j_sid, j_qty in jms_rows:
                jq = float(j_qty or 0)
                jpk = (j_po or "").strip().lower()
                jsk = (j_sid or "").strip().lower()
                if jpk or jsk:
                    jms_qty_by_po_site[(jpk, jsk)] = jms_qty_by_po_site.get((jpk, jsk), 0.0) + jq
                if jsk:
                    jms_qty_by_site[jsk] = jms_qty_by_site.get(jsk, 0.0) + jq
        except Exception:
            pass

        items = []
        upgradation_dirty = False
        for p in projects:
            item = self._map_project_to_item(p, today)
            pk = (p.po_no or "").strip().lower()
            sk_for_jms = (p.site_id or "").strip().lower()
            item.totalJmsQty = jms_qty_by_po_site.get((pk, sk_for_jms), jms_qty_by_site.get(sk_for_jms, 0.0))
            sk = (p.site_id or "").strip().lower()
            sn = (p.site_name or "").strip().lower()
            loc = (
                site_loc_by_code.get(sk)
                or site_loc_by_name.get(sn)
            )
            if loc:
                item.district = loc[0]
                item.town = loc[1]
            else:
                item.district = ""
                item.town = ""

            # For New Project rows, Site Name must strictly come from Master Sites (`indus_site_details`) by Site ID (blank if not present in Master)
            st_norm_for_site = str(p.project_status or "").strip().lower()
            if not st_norm_for_site or st_norm_for_site in ("new", "pending", "pm new"):
                item.siteName = site_name_from_master_by_code.get(sk, "") or (item.siteName or "").strip()
            elif sk in site_name_from_master_by_code and not (item.siteName or "").strip():
                item.siteName = site_name_from_master_by_code[sk]

            # Resolve authoritative Customer Name: PO starting digits first (prevents cross-customer leakage)
            po_clean = re.sub(r"\s+", "", str(p.po_no or "").strip())
            po_matched_cust = next((cname for pref, cname in po_prefix_customers if po_clean.startswith(pref)), None)
            if po_matched_cust:
                item.customerName = po_matched_cust
            elif not (item.customerName or "").strip():
                cust_candidates = site_cust_by_name.get(sn) or site_cust_by_code.get(sk) or []
                if cust_candidates:
                    item.customerName = cust_candidates[0]

            # Auto-update Upgradation Type from Master (`indus_customer_project_type`)
            ck_upg = _norm_cust(item.customerName or p.customer_name or "")
            ptk_upg = _norm_cust(p.project_type or "")
            sptk_upg = _norm_cust(p.sub_project_type or "")
            master_upg = (
                upg_by_cust_pt_sub.get((ck_upg, ptk_upg, sptk_upg))
                or upg_by_cust_sub.get((ck_upg, sptk_upg))
                or upg_by_pt_sub.get((ptk_upg, sptk_upg))
                or upg_by_sub.get(sptk_upg)
                or ""
            )
            if master_upg:
                item.upgradationType = master_upg
                if str(p.upgradation_type or "").strip() != master_upg:
                    p.upgradation_type = master_upg
                    upgradation_dirty = True

            stn_list = stn_by_po_site.get((pk, sk)) or (stn_by_po.get(pk) if pk else None) or []
            srn_list = srn_by_po_site.get((pk, sk)) or (srn_by_po.get(pk) if pk else None) or []
            item.stn = ", ".join(dict.fromkeys(stn_list)) if stn_list else "Not Required"
            item.srn = ", ".join(dict.fromkeys(srn_list)) if srn_list else "Not Required"

            # Active Projects status rule (YTS vs WIP) — preserve Hold, NR, Completed, New/Pending:
            # - If project has NO STN and NO SRN items -> WIP
            # - If project HAS STN and/or SRN items -> YTS until STN is Taken (if STN exists)
            #   AND SRN is Document To Be Process (if SRN exists), then turns to WIP.
            curr_st_upper = str(p.project_status or "").strip().upper()
            if curr_st_upper in ("YTS", "WIP"):
                has_stn_or_srn = bool(
                    stn_list or srn_list or _site_has_gbpa_stn_srn(pk, sk, item.customerName or "")
                )
                if not has_stn_or_srn:
                    derived_status = "WIP"
                else:
                    stn_ready = (not stn_list) or any(
                        str(s or "").strip().lower() in (
                            "taken", "i-map pending", "imap pending", "i map pending", "completed", "received"
                        )
                        for s in stn_list
                    )
                    srn_ready = (not srn_list) or any(
                        str(s or "").strip().lower() in (
                            "document to be process", "document to be processed",
                            "to be complete", "to be completed",
                            "e-way bill to be process", "eway bill to be process",
                            "to be return", "to be returned", "completed"
                        )
                        for s in srn_list
                    )
                    derived_status = "WIP" if ((stn_list or srn_list) and stn_ready and srn_ready) else "YTS"
                item.status = derived_status
                item.projectStatus = derived_status
                if curr_st_upper != derived_status:
                    p.project_status = derived_status
                    upgradation_dirty = True

            m_rows = (
                mat_by_po_site.get((pk, sk))
                or mat_by_site.get(sk)
                or mat_by_site_name.get(sn)
                or mat_by_po.get(pk)
                or []
            )
            has_gbpa_mat = _site_has_gbpa_materials_enabled(pk, sk, item.customerName or "")
            pid_k = str(p.project_id or "").strip().lower()
            pcode_k = str(p.project_code or "").strip().lower()
            has_mir_task = (
                ((pk, sk) in mir_task_by_po_site)
                or (sk in mir_task_by_site)
                or (pk in mir_task_by_po)
                or (pid_k in mir_task_by_pid)
                or (pcode_k in mir_task_by_pid)
            )
            item.materials = _derive_mat_status(m_rows, has_gbpa_mat, has_mir_task)
            items.append(item)

        if upgradation_dirty:
            try:
                self.db.commit()
            except Exception:
                self.db.rollback()

        return CommercialProjectListResponse(items=items, total=len(items))







    def save_pm_project_details(self, payload: SavePmProjectDetailsRequest) -> SavePmProjectDetailsResponse:



        """



        Persist Project Manager toggle configurations, tower specs, planning BOQ,



        and project status to PostgreSQL table `telecom_project`.



        """



        str_id = str(payload.project_id or "").strip()



        cleaned_id = str_id.replace("prj-", "").replace("PRJ-", "")



        pid = int(cleaned_id) if cleaned_id.isdigit() else None







        query = self.db.query(TelecomProject)



        proj = None



        if pid is not None:



            proj = query.filter(TelecomProject.project_id == pid).first()



        if not proj and payload.po_no and payload.site_id:



            proj = query.filter(



                func.lower(TelecomProject.po_no) == payload.po_no.strip().lower(),



                func.lower(TelecomProject.site_id) == payload.site_id.strip().lower()



            ).first()



        if not proj and payload.po_no:



            proj = query.filter(



                func.lower(TelecomProject.po_no) == payload.po_no.strip().lower()



            ).first()



        if not proj and str_id:



            proj = query.filter(



                func.lower(TelecomProject.project_code) == str_id.lower()



            ).first()







        if not proj:



            raise HTTPException(



                status_code=status.HTTP_404_NOT_FOUND,



                detail=f"Project with ID '{payload.project_id or payload.po_no}' not found."



            )







        def parse_numeric(val: Any) -> Optional[float]:



            if val is None or val == "":



                return None



            if isinstance(val, (int, float)):



                return float(val)



            cleaned = re.sub(r"[^\d.]", "", str(val))



            return float(cleaned) if cleaned else None







        if payload.tower_type is not None:



            proj.tower_type = payload.tower_type or None



        if payload.tower_height is not None:



            proj.tower_height = parse_numeric(payload.tower_height)



        eff_tower_type = payload.tower_type if payload.tower_type is not None else payload.towerType
        eff_tower_height = payload.tower_height if payload.tower_height is not None else payload.towerHeight
        eff_wind_speed = payload.wind_speed if payload.wind_speed is not None else payload.windSpeed
        eff_planning_boq = payload.planning_boq if payload.planning_boq is not None else payload.planningBoq

        if eff_tower_type is not None:
            proj.tower_type = eff_tower_type
        if eff_tower_height is not None:
            proj.tower_height = parse_numeric(eff_tower_height)
        if payload.sbc is not None:
            proj.sbc = parse_numeric(payload.sbc)
        if eff_wind_speed is not None:
            proj.wind_speed = parse_numeric(eff_wind_speed)
        if eff_planning_boq is not None:
            proj.planning_boq = eff_planning_boq

        # Auto-sync upgradation_type from Master (`indus_customer_project_type`)
        try:
            from sqlalchemy import text
            if proj.sub_project_type:
                norm_pt = re.sub(r"[^a-z0-9]", "", str(proj.project_type or "").lower())
                norm_spt = re.sub(r"[^a-z0-9]", "", str(proj.sub_project_type or "").lower())
                norm_cust = re.sub(r"[^a-z0-9]", "", str(proj.customer_name or "").lower())
                upg_candidates = self.db.execute(text(
                    """
                    SELECT COALESCE(NULLIF(TRIM(c.customer_name), ''), TRIM(pt.customer_name)) AS cname,
                           TRIM(COALESCE(pt.project_type, '')) AS ptype,
                           TRIM(COALESCE(pt.sub_project_type, '')) AS sptype,
                           TRIM(COALESCE(pt.upgradation_type, '')) AS utype
                    FROM indus_customer_project_type pt
                    LEFT JOIN customer c ON c.customer_id = pt.customer_id
                    WHERE COALESCE(TRIM(pt.upgradation_type), '') <> ''
                    """
                )).fetchall()
                matched_upg = ""
                for u_c, u_p, u_s, u_v in upg_candidates:
                    uc = re.sub(r"[^a-z0-9]", "", str(u_c or "").lower())
                    up = re.sub(r"[^a-z0-9]", "", str(u_p or "").lower())
                    us = re.sub(r"[^a-z0-9]", "", str(u_s or "").lower())
                    if us == norm_spt and (not norm_cust or uc == norm_cust) and (not norm_pt or up == norm_pt):
                        matched_upg = u_v
                        break
                if not matched_upg:
                    for u_c, u_p, u_s, u_v in upg_candidates:
                        us = re.sub(r"[^a-z0-9]", "", str(u_s or "").lower())
                        if us == norm_spt:
                            matched_upg = u_v
                            break
                if matched_upg:
                    proj.upgradation_type = matched_upg
        except Exception:
            pass







        # Store boolean true when user enabled toggle, false when user not enabled toggle

        proj.site_survey = bool(payload.site_survey) if payload.site_survey is not None else False

        proj.tsp_materials = bool(payload.tsp_materials) if payload.tsp_materials is not None else False

        proj.quality_audit = bool(payload.quality_audit) if payload.quality_audit is not None else False



        is_stn_enabled = bool(payload.stn) if payload.stn is not None else False

        proj.stn = is_stn_enabled

        if is_stn_enabled and not proj.stn_status:

            proj.stn_status = f"STN-{random.randint(1000, 9999)}"

        elif not is_stn_enabled:

            proj.stn_status = None



        proj.civil_works = bool(payload.civil_works) if payload.civil_works is not None else False

        proj.ptw = bool(payload.ptw) if payload.ptw is not None else False



        is_srn_enabled = bool(payload.srn) if payload.srn is not None else False

        proj.srn = is_srn_enabled

        if is_srn_enabled and not proj.srn_status:

            proj.srn_status = f"SRN-{random.randint(1000, 9999)}"

        elif not is_srn_enabled:

            proj.srn_status = None



        proj.electrical_works = bool(payload.electrical_works) if payload.electrical_works is not None else False



        add_appr_val = payload.additional_approval if payload.additional_approval is not None else getattr(payload, "additional_approve", None)

        is_add_appr_enabled = bool(add_appr_val) if add_appr_val is not None else False

        proj.additional_approval = is_add_appr_enabled

        if hasattr(proj, "additional_approve"):

            proj.additional_approve = is_add_appr_enabled



        is_cam_enabled = bool(payload.cam) if payload.cam is not None else False

        proj.cam = is_cam_enabled

        if is_cam_enabled and not proj.cam_status:

            proj.cam_status = f"CAM-{random.randint(100, 999)}"

        elif not is_cam_enabled:

            proj.cam_status = None



        proj.pole_mounts = bool(payload.pole_mounts) if payload.pole_mounts is not None else False

        proj.service_contract = bool(payload.service_contract) if payload.service_contract is not None else False







        if payload.project_status is not None:
            proj.project_status = payload.project_status
        else:
            is_stn_or_cam = bool(proj.stn or proj.srn or proj.cam)
            proj.project_status = "YTS" if is_stn_or_cam else "WIP"







        if payload.support_required is not None:



            proj.support_required = payload.support_required



        if payload.pending_with is not None:



            proj.pending_with = payload.pending_with







        try:



            self.db.commit()



            self.db.refresh(proj)



        except Exception as e:



            self.db.rollback()



            raise HTTPException(



                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,



                detail=f"Failed to update project details: {str(e)}"



            )







        updated_item = self._map_project_to_item(proj)



        return SavePmProjectDetailsResponse(



            success=True,



            message="Project details saved successfully.",



            project=updated_item



        )







    def update_project_status_fields(self, payload: Dict[str, Any]) -> Dict[str, Any]:

        """

        Updates project_status, support_required, pending_with, and remarks in `telecom_project`.

        """

        items = payload.get("items")

        if not items:

            items = [payload]



        updated_count = 0

        updated_records = []



        for item in items:

            pid = item.get("project_id") or item.get("projectId") or item.get("id")

            po_no = item.get("po_no") or item.get("poNo")

            site_id = item.get("site_id") or item.get("siteId")



            str_id = str(pid or "").strip().replace("prj-", "").replace("PRJ-", "")

            int_pid = int(str_id) if str_id.isdigit() else None



            query = self.db.query(TelecomProject)

            proj = None

            if int_pid is not None:

                proj = query.filter(TelecomProject.project_id == int_pid).first()

            if not proj and po_no and site_id:

                proj = query.filter(

                    func.lower(TelecomProject.po_no) == str(po_no).strip().lower(),

                    func.lower(TelecomProject.site_id) == str(site_id).strip().lower()

                ).first()

            if not proj and po_no:

                proj = query.filter(func.lower(TelecomProject.po_no) == str(po_no).strip().lower()).first()

            if not proj and site_id:

                proj = query.filter(func.lower(TelecomProject.site_id) == str(site_id).strip().lower()).first()



            if proj:

                new_status = item.get("project_status") or item.get("status")

                if new_status:

                    stat_clean = str(new_status).strip()

                    if stat_clean.upper() in ["NOT REQUIRED", "NR"]:

                        proj.project_status = "NR"

                    elif stat_clean.upper() == "HOLD":

                        proj.project_status = "HOLD"

                    elif stat_clean.upper() == "WIP":

                        proj.project_status = "WIP"

                    elif stat_clean.upper() == "YTS":

                        proj.project_status = "YTS"

                    elif stat_clean.upper() == "COMPLETED":

                        proj.project_status = "Completed"
                        # If project status is Completed and total jms_qty > 0 for this site/PO, move to PM JMS with 'JMS To Be Validate'
                        po_lines_q = self.db.query(TelecomIndusPo)
                        if proj.po_no:
                            po_lines_q = po_lines_q.filter(func.lower(TelecomIndusPo.po_no) == proj.po_no.strip().lower())
                        if proj.site_id:
                            po_lines_q = po_lines_q.filter(func.lower(TelecomIndusPo.site_id) == proj.site_id.strip().lower())
                        po_lines = po_lines_q.all()
                        total_jms_qty = sum(float(l.jms_qty or 0) for l in po_lines)
                        if total_jms_qty > 0:
                            proj.current_task = "JMS To Be Validate"
                            proj.pending_with = "Project Manager"
                            for l in po_lines:
                                l.jms_status = "Not Approved"
                        # Sync MIS PTW task_type to 'Document To Be Upload' for this Completed project
                        try:
                            from app.models.commercial_project import ProjectTask
                            from sqlalchemy import or_ as _or
                            ptw_tq = self.db.query(ProjectTask).filter(
                                _or(ProjectTask.e_ptw.is_(True), ProjectTask.h_ptw.is_(True), ProjectTask.m_ptw.is_(True))
                            )
                            if proj.po_no:
                                ptw_tq = ptw_tq.filter(func.lower(func.trim(ProjectTask.po_no)) == proj.po_no.strip().lower())
                            if proj.site_id:
                                ptw_tq = ptw_tq.filter(func.lower(func.trim(ProjectTask.site_id)) == proj.site_id.strip().lower())
                            for pt_rec in ptw_tq.all():
                                pt_rec.task_type = "Document To Be Upload"
                        except Exception:
                            pass

                    else:

                        proj.project_status = stat_clean



                if "support_required" in item or "supportRequired" in item:

                    proj.support_required = item.get("support_required") if "support_required" in item else item.get("supportRequired")

                if "pending_with" in item or "pendingWith" in item:

                    proj.pending_with = item.get("pending_with") if "pending_with" in item else item.get("pendingWith")

                if "remarks" in item:

                    proj.remarks = item.get("remarks")



                proj.updated_at = datetime.now()

                updated_count += 1

                updated_records.append({

                    "projectId": proj.project_id,

                    "poNo": proj.po_no,

                    "siteId": proj.site_id,

                    "status": proj.project_status,

                    "supportRequired": proj.support_required,

                    "pendingWith": proj.pending_with,

                    "remarks": proj.remarks

                })



        self.db.commit()

        return {

            "success": True,

            "updated_count": updated_count,

            "records": updated_records

        }







    def delete_project(self, project_id: Any) -> bool:



        """



        Delete a project record from `telecom_project` by project_id, project_code, or po_no.



        """



        str_id = str(project_id).strip()



        cleaned_id = str_id.replace("prj-", "").replace("PRJ-", "")



        pid = int(cleaned_id) if cleaned_id.isdigit() else None







        query = self.db.query(TelecomProject)



        proj = None



        if pid is not None:



            proj = query.filter(TelecomProject.project_id == pid).first()



        if not proj:



            proj = query.filter(



                (TelecomProject.project_code == str_id) |



                (TelecomProject.po_no == str_id)



            ).first()







        if not proj:



            return False







        self.db.delete(proj)



        self.db.commit()



        return True







    def delete_projects_bulk(self, project_ids: List[Any]) -> int:



        """



        Bulk delete project records from `telecom_project`.



        """



        deleted_count = 0



        for pid in project_ids:



            if self.delete_project(pid):



                deleted_count += 1



        return deleted_count







    def process_project_bulk_upload(self, file_content: bytes, filename: str = "") -> CommercialBulkUploadResponse:



        """



        Validate and bulk upload Project records into `telecom_project`.



        """



        if not file_content:



            raise HTTPException(



                status_code=status.HTTP_400_BAD_REQUEST,



                detail="Uploaded file is empty."



            )







        try:
            wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True, read_only=True)
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid Excel workbook or corrupted file: {str(e)}"
            )

        try:
            # Expected sheet: 'New Project & PO' or active
            sheet = wb["New Project & PO"] if "New Project & PO" in wb.sheetnames else wb.active
            if sheet is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="The workbook does not contain an active worksheet."
                )

            all_sheet_rows = list(sheet.iter_rows(values_only=True))
        finally:
            wb.close()

        # Extract headers from row 1
        raw_headers: List[str] = []
        if all_sheet_rows:
            for val in all_sheet_rows[0]:
                if val is not None and str(val).strip():
                    raw_headers.append(str(val).strip())
                else:
                    break







        norm_headers = [_normalize_header(h) for h in raw_headers]







        # Verify required Project template headers (Customer column is optional; matched from PO No starting digits)

        required_project_headers = ["pono", "podate", "potype", "projectid", "siteid"]

        missing_headers = [req for req in required_project_headers if not any(req in nh for nh in norm_headers)]

        if missing_headers:

            raise HTTPException(

                status_code=status.HTTP_400_BAD_REQUEST,

                detail=f"Invalid Project template. Expected headers: PO No, PO Date, PO Type, Project ID, Project Type, Sub-Project Type, Site ID, Site Name, PO Amount."

            )







        # Helper to get cell value by column name prefix



        def get_col_index(needle: str) -> Optional[int]:
            needle_norm = _normalize_header(needle)
            # Exact match first so e.g. 'subprojecttype' does not match 'projecttype'
            for idx, nh in enumerate(norm_headers, 1):
                if nh == needle_norm:
                    return idx
            for idx, nh in enumerate(norm_headers, 1):
                if needle_norm in nh or nh in needle_norm:
                    return idx
            return None







        idx_customer = get_col_index("customer")



        idx_pono = get_col_index("pono")



        idx_podate = get_col_index("podate")



        idx_potype = get_col_index("potype")



        idx_projid = get_col_index("projectid")



        idx_projtype = get_col_index("projecttype")



        idx_subprojtype = get_col_index("subprojecttype")



        idx_siteid = get_col_index("siteid")



        idx_sitename = get_col_index("sitename")



        idx_poamount = get_col_index("poamount")







        # Load all Master + existing Project reference sets in a SINGLE SQL round-trip
        # reusing self.db (ProjectSessionLocal already has search_path = project, master, public)
        from sqlalchemy import text

        def _norm_key(val: Any) -> str:
            s = str(val or "").strip().lower()
            if not s:
                return ""
            s = re.sub(r"\s*[-–—]\s*", "-", s)
            s = re.sub(r"\s+", " ", s)
            return s

        master_customers: Dict[str, str] = {}
        po_prefix_to_customer: List[Tuple[str, str]] = []
        master_project_types: Set[str] = set()
        master_sub_project_types: Set[str] = set()
        master_project_type_pairs: Set[Tuple[str, str]] = set()
        master_site_codes: Set[str] = set()
        existing_po_site_pairs: Set[Tuple[str, str]] = set()

        ref_rows = self.db.execute(text("""
            SELECT 'cust' AS kind, customer_name AS v1, legal_name AS v2 FROM customer
            UNION ALL
            SELECT 'cust_code' AS kind, customer_code AS v1, customer_name AS v2 FROM customer
            UNION ALL
            SELECT 'cust_po_prefix' AS kind, po_stating_3_digits AS v1, customer_name AS v2 FROM customer
            WHERE COALESCE(TRIM(po_stating_3_digits), '') <> ''
            UNION ALL
            SELECT 'pt'   AS kind, project_type AS v1, sub_project_type AS v2 FROM indus_customer_project_type
            UNION ALL
            SELECT 'site' AS kind, site_code AS v1, NULL AS v2 FROM indus_site_details
            UNION ALL
            SELECT 'proj' AS kind, po_no AS v1, site_id AS v2 FROM telecom_project
        """)).fetchall()

        for kind, v1, v2 in ref_rows:
            raw1 = str(v1 or "").strip()
            raw2 = str(v2 or "").strip()
            s1 = raw1.lower()
            s2 = raw2.lower()
            n1 = _norm_key(raw1)
            n2 = _norm_key(raw2)
            if kind == "cust":
                canonical = raw1 or raw2
                for k in (s1, n1, s2, n2):
                    if k:
                        master_customers.setdefault(k, canonical)
            elif kind == "cust_code":
                canonical = raw2 or raw1
                for k in (s1, n1):
                    if k:
                        master_customers.setdefault(k, canonical)
            elif kind == "cust_po_prefix":
                if raw1 and raw2:
                    po_prefix_to_customer.append((re.sub(r"\s+", "", raw1), raw2))
            elif kind == "pt":
                if s1:
                    master_project_types.add(s1)
                    master_project_types.add(n1)
                if s2:
                    master_sub_project_types.add(s2)
                    master_sub_project_types.add(n2)
                if s1 and s2:
                    master_project_type_pairs.add((s1, s2))
                    master_project_type_pairs.add((n1, n2))
            elif kind == "site":
                if s1:
                    master_site_codes.add(s1)
                    master_site_codes.add(n1)
            elif kind == "proj":
                if s1 and s2:
                    existing_po_site_pairs.add((s1, s2))

        # Sort prefixes longest-first for deterministic matching
        po_prefix_to_customer.sort(key=lambda x: len(x[0]), reverse=True)

        def _format_cell_for_report(val: Any) -> str:
            if val is None:
                return ""
            if isinstance(val, datetime):
                return val.strftime("%d/%m/%Y")
            if isinstance(val, date):
                return val.strftime("%d/%m/%Y")
            return str(val).strip()

        def _cell(vals: Tuple[Any, ...], one_based_idx: Optional[int]) -> Any:
            if not one_based_idx or one_based_idx > len(vals):
                return None
            return vals[one_based_idx - 1]

        row_errors: List[str] = []
        error_rows: List[Dict[str, Any]] = []
        valid_records: List[Dict[str, Any]] = []
        seen_file_po_sites: Set[Tuple[str, str]] = set()
        total_data_rows = 0
        num_headers = len(raw_headers)

        for row_idx, raw_tuple in enumerate(all_sheet_rows[1:], start=2):
            row_values = list(raw_tuple[:num_headers]) + [None] * max(0, num_headers - len(raw_tuple))
            if not any(v is not None and str(v).strip() for v in row_values):
                continue

            total_data_rows += 1
            raw_row_map: Dict[str, Any] = {
                raw_headers[c_idx]: _format_cell_for_report(row_values[c_idx])
                for c_idx in range(num_headers)
            }

            raw_po_val = _cell(raw_tuple, idx_pono)
            if isinstance(raw_po_val, float) and raw_po_val.is_integer():
                po_no = str(int(raw_po_val))
            else:
                po_no = str(raw_po_val or "").strip()
                if re.fullmatch(r"\d+\.0+", po_no):
                    po_no = po_no.split(".")[0]
            customer = str(_cell(raw_tuple, idx_customer) or "").strip() if idx_customer else ""
            po_date_raw = _cell(raw_tuple, idx_podate)
            po_type = str(_cell(raw_tuple, idx_potype) or "").strip()
            project_code = str(_cell(raw_tuple, idx_projid) or "").strip()
            project_type = str(_cell(raw_tuple, idx_projtype) or "").strip()
            sub_project_type = str(_cell(raw_tuple, idx_subprojtype) or "").strip()
            site_id = str(_cell(raw_tuple, idx_siteid) or "").strip()
            site_name = str(_cell(raw_tuple, idx_sitename) or "").strip()
            po_amount_raw = _cell(raw_tuple, idx_poamount)

            row_specific_errors: List[str] = []

            # 1. Required fields & PO starting digits -> Master Customer resolution (strict per-customer isolation)
            if not po_no:
                row_specific_errors.append("PO No is required.")
            else:
                po_digits = re.sub(r"\s+", "", po_no)
                matched_by_prefix = next(
                    (cname for pref, cname in po_prefix_to_customer if po_digits.startswith(pref)),
                    None,
                )
                if matched_by_prefix:
                    # If an optional Customer column was also provided, ensure it doesn't conflict with PO prefix
                    if customer:
                        provided_canonical = master_customers.get(customer.lower()) or master_customers.get(_norm_key(customer))
                        if provided_canonical and _norm_key(provided_canonical) != _norm_key(matched_by_prefix):
                            row_specific_errors.append(
                                f"PO No '{po_no}' belongs to customer '{matched_by_prefix}', not '{customer}'."
                            )
                        else:
                            customer = matched_by_prefix
                    else:
                        customer = matched_by_prefix
                    if "Customer" not in raw_row_map:
                        raw_row_map["Customer"] = customer
                else:
                    row_specific_errors.append(
                        f"PO No '{po_no}' starting digits do not match any Master Customer PO prefix."
                    )

            pt_key = _norm_key(project_type)
            spt_key = _norm_key(sub_project_type)
            site_key = _norm_key(site_id)

            if not project_type:
                row_specific_errors.append("Project Type is required.")
            elif project_type.lower() not in master_project_types and pt_key not in master_project_types:
                row_specific_errors.append(f"Project Type '{project_type}' not found in Master Projects.")

            if not sub_project_type:
                row_specific_errors.append("Sub-Project Type is required.")
            elif sub_project_type.lower() not in master_sub_project_types and spt_key not in master_sub_project_types:
                row_specific_errors.append(f"Sub-Project Type '{sub_project_type}' not found in Master Projects.")
            elif project_type and (project_type.lower() in master_project_types or pt_key in master_project_types):
                if (project_type.lower(), sub_project_type.lower()) not in master_project_type_pairs and (pt_key, spt_key) not in master_project_type_pairs:
                    row_specific_errors.append(
                        f"Project Type '{project_type}' with Sub-Project Type '{sub_project_type}' not found in Master Projects."
                    )

            if not site_id:
                row_specific_errors.append("Site ID is required.")
            elif site_id.lower() not in master_site_codes and site_key not in master_site_codes:
                row_specific_errors.append(f"Site ID '{site_id}' not found in Master Sites.")

            po_date = _parse_date(po_date_raw)
            if po_date_raw is not None and str(po_date_raw).strip() and po_date is None:
                row_specific_errors.append(
                    f"Invalid date format '{po_date_raw}' for PO Date. Please use DD/MM/YYYY or YYYY-MM-DD."
                )

            po_amount = _parse_numeric(po_amount_raw)

            # 2. Composite (PO No, Site ID) uniqueness:
            #    Same PO No + same Site ID is NOT allowed (within file or DB),
            #    but same PO No with different Site ID AND same Site ID with different PO No ARE allowed.
            if po_no and site_id:
                po_site_key = (po_no.lower(), site_id.lower())
                if po_site_key in seen_file_po_sites:
                    row_specific_errors.append(
                        f"Duplicate PO No '{po_no}' with Site ID '{site_id}' within upload file."
                    )
                elif po_site_key in existing_po_site_pairs:
                    row_specific_errors.append(
                        f"PO No '{po_no}' with Site ID '{site_id}' already exists in database."
                    )
                else:
                    seen_file_po_sites.add(po_site_key)

            if row_specific_errors:
                remark_text = "; ".join(row_specific_errors)
                err_row = dict(raw_row_map)
                err_row["Error Remarks"] = remark_text
                error_rows.append(err_row)
                row_errors.append(f"Row {row_idx}: {remark_text}")
            else:
                valid_records.append({
                    "row_idx": row_idx,
                    "customer_name": customer,
                    "po_no": po_no,
                    "po_date": po_date,
                    "po_type": po_type,
                    "project_code": project_code,
                    "project_type": project_type,
                    "sub_project_type": sub_project_type,
                    "site_id": site_id,
                    "site_name": site_name,
                    "po_amount": po_amount,
                })

        if total_data_rows == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No data rows found in uploaded file."
            )

        # Insert valid rows into telecom_project
        imported_count = 0
        if valid_records:
            try:
                new_projects = []
                for item in valid_records:
                    proj = TelecomProject(
                        company_name="Nexus",
                        customer_name=item["customer_name"],
                        po_no=item["po_no"],
                        po_date=item["po_date"],
                        po_type=item["po_type"],
                        project_code=item["project_code"],
                        project_type=item["project_type"],
                        sub_project_type=item["sub_project_type"],
                        site_id=item["site_id"],
                        site_name=item["site_name"],
                        po_amount=item["po_amount"],
                        project_status="New",
                        po_status="Open",
                    )
                    new_projects.append(proj)

                self.db.add_all(new_projects)
                self.db.commit()
                imported_count = len(new_projects)
            except Exception as e:
                self.db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Database transaction failed: {str(e)}"
                )

        error_count = len(error_rows)
        if error_count == 0:
            msg = f"Successfully imported {imported_count} project record(s)."
        elif imported_count > 0:
            msg = f"Imported {imported_count} project record(s) with {error_count} error row(s)."
        else:
            msg = f"Upload failed: {error_count} error row(s) found. Download the error report for details."

        return CommercialBulkUploadResponse(
            success=(error_count == 0),
            message=msg,
            imported_count=imported_count,
            total_count=total_data_rows,
            error_count=error_count,
            errors=row_errors,
            template_headers=raw_headers,
            error_rows=error_rows,
        )







    def process_po_bulk_upload(self, file_content: bytes, filename: str = "") -> CommercialBulkUploadResponse:



        """



        Validate and bulk upload PO Line Item records into `telecom_indus_po`.



        Enforces Critical Duplicate Item-Code Business Rule:



        The same PO number + the same Site ID must not contain the same Item Code more than once.



        """



        if not file_content:



            raise HTTPException(



                status_code=status.HTTP_400_BAD_REQUEST,



                detail="Uploaded file is empty."



            )







        try:
            wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True, read_only=True)
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid Excel workbook or corrupted file: {str(e)}"
            )

        try:
            sheet = wb["New Project & PO"] if "New Project & PO" in wb.sheetnames else wb.active
            if sheet is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="The workbook does not contain an active worksheet."
                )
            all_sheet_rows = list(sheet.iter_rows(values_only=True))
        finally:
            wb.close()

        raw_headers: List[str] = []
        if all_sheet_rows:
            for val in all_sheet_rows[0]:
                if val is not None and str(val).strip():
                    raw_headers.append(str(val).strip())
                else:
                    break

        norm_headers = [_normalize_header(h) for h in raw_headers]

        # Verify required PO template headers
        required_po_headers = ["pono", "siteid", "itemcode"]
        missing_headers = [req for req in required_po_headers if not any(req in nh for nh in norm_headers)]

        if missing_headers:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid PO template. Expected headers: Project ID, PO No, PO Date, Site ID, Line No, Item Code, Description, Qty, Rate."
            )

        def get_col_index(needle: str) -> Optional[int]:
            needle_norm = _normalize_header(needle)
            for idx, nh in enumerate(norm_headers, 1):
                if nh == needle_norm:
                    return idx
            for idx, nh in enumerate(norm_headers, 1):
                if needle_norm in nh or nh in needle_norm:
                    return idx
            return None

        idx_projid = get_col_index("projectid")
        idx_pono = get_col_index("pono")
        idx_podate = get_col_index("podate")
        idx_siteid = get_col_index("siteid")
        idx_lineno = get_col_index("lineno") or get_col_index("line")
        idx_itemcode = get_col_index("itemcode")
        idx_desc = get_col_index("description") or get_col_index("desc")
        idx_uom = get_col_index("uom")
        idx_qty = get_col_index("qty") or get_col_index("quantity")
        idx_rate = get_col_index("rate") or get_col_index("price")
        idx_gst = get_col_index("gst")
        idx_amount = get_col_index("amount")

        # Load existing projects, Master Customer PO prefixes, Master Sites, Master GBPA items, and existing PO lines in ONE SQL round-trip
        from sqlalchemy import text
        uploaded_project_po_sites: Dict[Tuple[str, str], str] = {}
        po_prefix_to_customer: List[Tuple[str, str]] = []
        master_site_name_by_code: Dict[str, str] = {}
        gbpa_items_by_code: Dict[str, Dict[str, Any]] = {}
        existing_po_site_item_pairs: Set[Tuple[str, str, str]] = set()

        ref_rows = self.db.execute(text("""
            SELECT 'proj' AS kind, po_no AS v1, site_id AS v2, customer_name AS v3, NULL::numeric AS n1, NULL::numeric AS n2
            FROM telecom_project
            UNION ALL
            SELECT 'cust_prefix' AS kind, po_stating_3_digits AS v1, customer_name AS v2, NULL AS v3, NULL::numeric AS n1, NULL::numeric AS n2
            FROM customer
            WHERE COALESCE(TRIM(po_stating_3_digits), '') <> ''
              AND COALESCE(TRIM(customer_name), '') <> ''
            UNION ALL
            SELECT 'site' AS kind, site_code AS v1, site_name AS v2, NULL AS v3, NULL::numeric AS n1, NULL::numeric AS n2
            FROM indus_site_details
            WHERE COALESCE(TRIM(site_code), '') <> ''
            UNION ALL
            SELECT 'gbpa' AS kind, item_code AS v1, uom AS v2, NULL AS v3, gst_rate AS n1, rate AS n2
            FROM indus_customer_gbpa
            WHERE item_code IS NOT NULL AND TRIM(item_code) <> ''
            UNION ALL
            SELECT 'po'   AS kind, po_no AS v1, site_id AS v2, item_code AS v3, NULL::numeric AS n1, NULL::numeric AS n2
            FROM telecom_indus_po
            WHERE po_no IS NOT NULL AND item_code IS NOT NULL
        """)).fetchall()

        for kind, v1, v2, v3, n1, n2 in ref_rows:
            raw1 = str(v1 or "").strip()
            raw2 = str(v2 or "").strip()
            raw3 = str(v3 or "").strip()
            s1 = raw1.lower()
            s2 = raw2.lower()
            s3 = raw3.lower()
            if kind == "proj":
                if s1 and s2:
                    uploaded_project_po_sites[(s1, s2)] = raw3 or "Indus Towers Ltd"
            elif kind == "cust_prefix":
                if raw1 and raw2:
                    po_prefix_to_customer.append((re.sub(r"\s+", "", raw1), raw2))
            elif kind == "site":
                if s1 and raw2:
                    master_site_name_by_code.setdefault(s1, raw2)
            elif kind == "gbpa":
                if s1:
                    gbpa_items_by_code[s1] = {
                        "uom": raw2,
                        "gst_rate": _parse_numeric(n1),
                        "rate": _parse_numeric(n2),
                    }
            elif kind == "po":
                if s1 and s3:
                    existing_po_site_item_pairs.add((s1, s2, s3))

        po_prefix_to_customer.sort(key=lambda x: len(x[0]), reverse=True)

        def _format_cell_for_report(val: Any) -> str:
            if val is None:
                return ""
            if isinstance(val, (datetime, date)):
                return val.strftime("%d/%m/%Y")
            return str(val).strip()

        def _cell(vals: Tuple[Any, ...], one_based_idx: Optional[int]) -> Any:
            if not one_based_idx or one_based_idx > len(vals):
                return None
            return vals[one_based_idx - 1]

        def _clean_code_str(val: Any) -> str:
            if val is None:
                return ""
            if isinstance(val, float) and val.is_integer():
                return str(int(val))
            s = str(val).strip()
            if re.fullmatch(r"\d+\.0+", s):
                return s.split(".")[0]
            return s

        row_errors: List[str] = []
        error_rows: List[Dict[str, Any]] = []
        valid_records: List[Dict[str, Any]] = []
        seen_file_po_items: Set[Tuple[str, str, str]] = set()
        total_data_rows = 0
        num_headers = len(raw_headers)

        for row_idx, raw_tuple in enumerate(all_sheet_rows[1:], start=2):
            row_values = list(raw_tuple[:num_headers]) + [None] * max(0, num_headers - len(raw_tuple))
            if not any(v is not None and str(v).strip() for v in row_values):
                continue

            total_data_rows += 1
            raw_row_map: Dict[str, Any] = {
                raw_headers[c_idx]: _format_cell_for_report(row_values[c_idx])
                for c_idx in range(num_headers)
            }

            project_code = _clean_code_str(_cell(raw_tuple, idx_projid))
            po_no = _clean_code_str(_cell(raw_tuple, idx_pono))
            po_date_raw = _cell(raw_tuple, idx_podate)
            site_id = str(_cell(raw_tuple, idx_siteid) or "").strip()
            line_no = _clean_code_str(_cell(raw_tuple, idx_lineno))
            item_code = str(_cell(raw_tuple, idx_itemcode) or "").strip()
            description = str(_cell(raw_tuple, idx_desc) or "").strip()
            uom = str(_cell(raw_tuple, idx_uom) or "").strip()
            qty_raw = _cell(raw_tuple, idx_qty)
            rate_raw = _cell(raw_tuple, idx_rate)
            gst_raw = _cell(raw_tuple, idx_gst)
            amount_raw = _cell(raw_tuple, idx_amount)

            row_specific_errors: List[str] = []

            # Require every column present in the uploaded PO template to have a value
            for c_idx in range(num_headers):
                col_val = row_values[c_idx]
                if col_val is None or not str(col_val).strip():
                    row_specific_errors.append(f"{raw_headers[c_idx]} is required.")

            if not idx_pono and not po_no:
                row_specific_errors.append("PO No is required.")
            if not idx_siteid and not site_id:
                row_specific_errors.append("Site ID is required.")
            if not idx_itemcode and not item_code:
                row_specific_errors.append("Item Code is required.")

            po_date = _parse_date(po_date_raw)
            if po_date_raw is not None and str(po_date_raw).strip() and po_date is None:
                row_specific_errors.append(
                    f"Invalid date format '{po_date_raw}' for PO Date. Please use DD/MM/YYYY or YYYY-MM-DD."
                )

            # Rule 1: If (PO No, Site ID) already exists in telecom_project -> attach PO line to existing PO No tab.
            #         If NOT exists -> resolve Customer by PO starting digits and create a new row in Commercial New Project page.
            matched_customer = ""
            exists_in_projects = False
            if po_no and site_id:
                po_site_key = (po_no.lower(), site_id.lower())
                if po_site_key in uploaded_project_po_sites:
                    exists_in_projects = True
                    matched_customer = uploaded_project_po_sites[po_site_key]
                else:
                    po_digits = re.sub(r"\s+", "", po_no)
                    matched_by_prefix = next(
                        (cname for pref, cname in po_prefix_to_customer if po_digits.startswith(pref)),
                        None,
                    )
                    if matched_by_prefix:
                        matched_customer = matched_by_prefix
                    else:
                        row_specific_errors.append(
                            f"PO No '{po_no}' starting digits do not match any Master Customer PO prefix."
                        )

            # Rule 2: Item Code must match GBPA page in Master login
            gbpa_info: Dict[str, Any] = {}
            if item_code:
                gbpa_match = gbpa_items_by_code.get(item_code.lower())
                if gbpa_match is None:
                    row_specific_errors.append(f"Item Code '{item_code}' not found in Master GBPA.")
                else:
                    gbpa_info = gbpa_match

            # Rule 3: No duplicate (PO No, Site ID, Item Code) within file or in database
            if po_no and item_code:
                po_item_key = (po_no.lower(), site_id.lower(), item_code.lower())
                if po_item_key in seen_file_po_items:
                    row_specific_errors.append(
                        f"Duplicate PO No '{po_no}', Site ID '{site_id}' with Item Code '{item_code}' within upload file."
                    )
                elif po_item_key in existing_po_site_item_pairs:
                    row_specific_errors.append(
                        f"PO No '{po_no}', Site ID '{site_id}' with Item Code '{item_code}' already exists in database."
                    )
                else:
                    seen_file_po_items.add(po_item_key)

            # Retrieve UOM, GST, Amount from Master GBPA
            if not uom and gbpa_info.get("uom"):
                uom = gbpa_info["uom"]

            qty = _parse_numeric(qty_raw)
            rate = _parse_numeric(rate_raw)
            if rate == Decimal("0") and gbpa_info.get("rate"):
                rate = gbpa_info["rate"]

            base_amt = (qty * rate).quantize(Decimal("0.01"))

            gst = _parse_numeric(gst_raw)
            if gst == Decimal("0") and gbpa_info.get("gst_rate"):
                gst = (base_amt * gbpa_info["gst_rate"] / Decimal("100")).quantize(Decimal("0.01"))

            amount = _parse_numeric(amount_raw)
            if amount == Decimal("0") and (base_amt > 0 or gst > 0):
                amount = (base_amt + gst).quantize(Decimal("0.01"))

            if row_specific_errors:
                remark_text = "; ".join(row_specific_errors)
                err_row = dict(raw_row_map)
                err_row["Error Remarks"] = remark_text
                error_rows.append(err_row)
                row_errors.append(f"Row {row_idx}: {remark_text}")
            else:
                valid_records.append({
                    "row_idx": row_idx,
                    "customer_name": matched_customer,
                    "exists_in_projects": exists_in_projects,
                    "project_code": project_code,
                    "po_date": po_date,
                    "po_no": po_no,
                    "site_id": site_id,
                    "line_number": line_no,
                    "item_code": item_code,
                    "item_description": description,
                    "uom": uom,
                    "po_qty": qty,
                    "po_rate": rate,
                    "gst_amount": gst,
                    "po_amount": base_amt if base_amt > 0 else amount,
                    "po_total_amount": amount,
                })

        if total_data_rows == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No PO data rows found in uploaded file."
            )

        imported_count = 0
        if valid_records:
            try:
                # For any (PO No, Site ID) NOT yet in telecom_project, create a New Project row
                # so it stays in Commercial Login -> New Project page (with Site Name strictly from Master Sites).
                new_project_groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
                for item in valid_records:
                    if item.get("exists_in_projects"):
                        continue
                    gk = (str(item["po_no"]).lower(), str(item["site_id"]).lower())
                    if gk not in new_project_groups:
                        new_project_groups[gk] = {
                            "customer_name": item["customer_name"],
                            "po_no": item["po_no"],
                            "po_date": item.get("po_date"),
                            "project_code": item.get("project_code") or "",
                            "site_id": item["site_id"],
                            "site_name": master_site_name_by_code.get(str(item["site_id"]).lower(), ""),
                            "po_amount": Decimal("0"),
                        }
                    new_project_groups[gk]["po_amount"] += (item["po_amount"] or Decimal("0"))
                    if not new_project_groups[gk]["project_code"] and item.get("project_code"):
                        new_project_groups[gk]["project_code"] = item["project_code"]
                    if not new_project_groups[gk]["po_date"] and item.get("po_date"):
                        new_project_groups[gk]["po_date"] = item["po_date"]

                for grp in new_project_groups.values():
                    self.db.add(TelecomProject(
                        company_name="Nexus",
                        customer_name=grp["customer_name"],
                        po_no=grp["po_no"],
                        po_date=grp["po_date"],
                        project_code=grp["project_code"],
                        site_id=grp["site_id"],
                        site_name=grp["site_name"],
                        po_amount=grp["po_amount"],
                        project_status="New",
                        po_status="Open",
                    ))

                new_pos = []
                for item in valid_records:
                    po_entry = TelecomIndusPo(
                        company_name="Nexus",
                        customer_name=item["customer_name"],
                        po_no=item["po_no"],
                        site_id=item["site_id"],
                        line_number=item["line_number"],
                        item_code=item["item_code"],
                        item_description=item["item_description"],
                        uom=item["uom"],
                        po_qty=item["po_qty"],
                        po_rate=item["po_rate"],
                        po_amount=item["po_amount"],
                        gst_amount=item["gst_amount"],
                        po_total_amount=item["po_total_amount"],
                    )
                    new_pos.append(po_entry)

                self.db.add_all(new_pos)
                self.db.flush()

                # Compare uploaded PO item codes against Master Project Transport Details
                # (`indus_customer_projects_type_additional_transport`). Any transport item_code
                # not present in the uploaded PO is inserted with qty=0 and po_amendment_type='Project Added'
                # so it displays in red with qty=0 in the PO No tab.
                try:
                    uploaded_po_keys = {}
                    for item in valid_records:
                        po_k = str(item["po_no"] or "").strip()
                        site_k = str(item["site_id"] or "").strip()
                        if not po_k:
                            continue
                        pair = (po_k, site_k)
                        uploaded_po_keys.setdefault(pair, set()).add(str(item["item_code"] or "").strip().lower())

                    for (u_po, u_site), u_codes in uploaded_po_keys.items():
                        # Also include any existing item codes already in telecom_indus_po for this PO/Site
                        ex_q = self.db.query(TelecomIndusPo.item_code).filter(TelecomIndusPo.po_no == u_po)
                        if u_site:
                            ex_q = ex_q.filter(TelecomIndusPo.site_id == u_site)
                        existing_codes = {str(r[0] or "").strip().lower() for r in ex_q.all() if r[0]}
                        present_codes = u_codes | existing_codes

                        # Resolve project_type, sub_project_type, customer_name from telecom_project
                        pq = self.db.query(TelecomProject).filter(TelecomProject.po_no == u_po)
                        if u_site:
                            proj_row = pq.filter(TelecomProject.site_id == u_site).first() or pq.first()
                        else:
                            proj_row = pq.first()
                        if not proj_row:
                            continue

                        p_cust = str(proj_row.customer_name or "").strip()
                        p_type = str(proj_row.project_type or "").strip()
                        p_sub = str(proj_row.sub_project_type or "").strip()
                        if not p_sub and not p_type:
                            continue

                        tr_rows = self.db.execute(text("""
                            SELECT t.item_code, t.item_description, t.customer_name,
                                   g.uom AS gbpa_uom, g.rate AS gbpa_rate
                            FROM indus_customer_projects_type_additional_transport t
                            LEFT JOIN customer c ON c.customer_id = t.customer_id
                            LEFT JOIN LATERAL (
                                SELECT uom, rate FROM indus_customer_gbpa
                                WHERE LOWER(TRIM(COALESCE(item_code, ''))) = LOWER(TRIM(COALESCE(t.item_code, '')))
                                ORDER BY (customer_id = t.customer_id) DESC NULLS LAST
                                LIMIT 1
                            ) g ON TRUE
                            WHERE COALESCE(TRIM(t.item_code), '') <> ''
                              AND LOWER(COALESCE(t.status, 'active')) NOT LIKE '%in%'
                              AND (:p_sub = '' OR LOWER(TRIM(COALESCE(t.sub_project_type, ''))) = LOWER(:p_sub))
                              AND (:p_type = '' OR LOWER(TRIM(COALESCE(t.project_type, ''))) = LOWER(:p_type))
                              AND (
                                  :p_cust = ''
                                  OR LOWER(TRIM(COALESCE(c.customer_name, t.customer_name, ''))) = LOWER(:p_cust)
                              )
                        """), {"p_sub": p_sub, "p_type": p_type, "p_cust": p_cust}).fetchall()

                        seen_missing = set()
                        for tr_code, tr_desc, tr_cust, g_uom, g_rate in tr_rows:
                            code_str = str(tr_code or "").strip()
                            code_low = code_str.lower()
                            if not code_low or code_low in present_codes or code_low in seen_missing:
                                continue
                            seen_missing.add(code_low)
                            present_codes.add(code_low)
                            missing_entry = TelecomIndusPo(
                                company_name="Nexus",
                                customer_name=p_cust or str(tr_cust or "").strip() or None,
                                po_no=u_po,
                                site_id=u_site or proj_row.site_id,
                                line_number=None,
                                item_code=code_str,
                                item_description=str(tr_desc or code_str).strip(),
                                uom=str(g_uom or "Nos").strip(),
                                po_qty=Decimal("0"),
                                po_rate=Decimal(str(g_rate or 0)),
                                po_amount=None,
                                gst_amount=Decimal("0"),
                                po_total_amount=Decimal("0"),
                                po_amendment_type="Project Added",
                            )
                            self.db.add(missing_entry)
                except Exception as tr_err:
                    print(f"[PO Bulk Upload] Transport details check skipped: {tr_err}")

                # Do NOT auto-move projects to JMS on PO bulk upload; a project enters JMS only when
                # project_status == 'Completed' and jms_qty == 0 (starting with 'JMS To Be Validate').
                self.db.commit()
                imported_count = len(new_pos)
            except Exception as e:
                self.db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Database transaction failed: {str(e)}"
                )

        error_count = len(error_rows)
        if error_count == 0:
            msg = f"Successfully imported {imported_count} PO record(s)."
        elif imported_count > 0:
            msg = f"Imported {imported_count} PO record(s) with {error_count} error row(s)."
        else:
            msg = f"PO upload failed: {error_count} error row(s) found. Download the error report for details."

        return CommercialBulkUploadResponse(
            success=(error_count == 0),
            message=msg,
            imported_count=imported_count,
            total_count=total_data_rows,
            error_count=error_count,
            errors=row_errors,
            template_headers=raw_headers,
            error_rows=error_rows,
        )







    def get_jms_projects_list(self) -> Dict[str, Any]:
        """
        Return uploaded PO records grouped by (po_no, site_id) from `telecom_indus_po`
        enriched with matching `telecom_project` metadata for the Commercial Manager JMS page.
        Defaults task to 'JMS to be validate'.
        """
        from sqlalchemy import text

        rows = self.db.execute(text("""
            WITH po_summary AS (
                SELECT
                    MIN(project_po_line_item_id) AS first_po_id,
                    TRIM(po_no) AS po_no,
                    TRIM(site_id) AS site_id,
                    MAX(customer_name) AS customer_name,
                    COALESCE(SUM(COALESCE(jms_amount, COALESCE(po_rate, 0) * COALESCE(jms_qty, po_qty, 0))), 0) AS total_amount,
                    COALESCE(SUM(COALESCE(jms_qty, 0)), 0) AS total_jms_qty,
                    COUNT(*) AS line_count,
                    MIN(created_at) AS first_created_at
                FROM telecom_indus_po
                WHERE po_no IS NOT NULL AND TRIM(po_no) <> ''
                GROUP BY TRIM(po_no), TRIM(site_id)
            )
            SELECT
                ps.first_po_id,
                ps.po_no,
                ps.site_id,
                COALESCE(NULLIF(TRIM(tp.customer_name), ''), ps.customer_name, 'Indus Towers Ltd') AS customer_name,
                ps.total_amount,
                ps.line_count,
                ps.first_created_at,
                tp.project_id,
                tp.project_code,
                tp.site_name,
                tp.project_type,
                tp.sub_project_type,
                tp.po_type,
                tp.po_revision_number,
                tp.po_date,
                tp.completion_date,
                tp.current_task,
                tp.project_status,
                tp.support_required,
                tp.pending_with,
                tp.remarks,
                tp.po_amendment_ref_id,
                tp.po_reference_number,
                tp.wcc_no,
                tp.wcc_submission_date,
                tp.receipt_no,
                COALESCE(ps.total_jms_qty, 0) AS total_jms_qty
            FROM po_summary ps
            LEFT JOIN telecom_project tp
                ON LOWER(TRIM(tp.po_no)) = LOWER(ps.po_no)
               AND LOWER(TRIM(tp.site_id)) = LOWER(COALESCE(ps.site_id, ''))
            ORDER BY ps.first_po_id DESC
        """)).fetchall()

        today = date.today()
        items: List[Dict[str, Any]] = []
        for r in rows:
            (
                first_po_id, po_no, site_id, customer_name, total_amount, line_count, first_created_at,
                project_id, project_code, site_name, project_type, sub_project_type, po_type, po_revision_number,
                po_date, completion_date, current_task, project_status, support_required, pending_with, remarks,
                po_amendment_ref_id, po_reference_number, wcc_no, wcc_submission_date, receipt_no,
                total_jms_qty
            ) = r

            raw_task = str(current_task or "").strip()
            t_low = raw_task.lower()
            p_stat_low = str(project_status or "").strip().lower()
            if (
                t_low == "to be submit"
                or any(skip in t_low for skip in ("wcc", "po amend", "amendment", "receivable", "invoice"))
                or bool(po_amendment_ref_id or po_reference_number or wcc_no or wcc_submission_date or receipt_no)
            ):
                continue

            # Only include rows that have genuinely entered the JMS workflow:
            # - Completed project with jms_qty > 0 -> enters PM JMS as 'JMS To Be Validate'
            # - Or explicit JMS task ('JMS To Be Validate', 'Approval Pending', 'JMS Approval Pending', 'JMS To Be Process', 'Rejected')
            #   on a project that is NOT still in active execution status (YTS / WIP / HOLD / NR / New / Survey Completed).
            is_still_active_exec = p_stat_low in ("yts", "wip", "hold", "nr", "new", "survey completed")
            has_explicit_jms_task = (not is_still_active_exec) and bool(t_low) and (
                "jms" in t_low or "approval pending" in t_low or t_low == "rejected"
            )
            is_completed_with_jms = (p_stat_low == "completed" and float(total_jms_qty or 0) > 0)
            if not has_explicit_jms_task and not is_completed_with_jms:
                continue

            if "jms to be process" in t_low:
                norm_task = "JMS To Be Process"
            elif "reject" in t_low:
                norm_task = "Rejected"
            elif "validate" in t_low or (is_completed_with_jms and not t_low):
                norm_task = "JMS To Be Validate"
            elif "approval" in t_low or "pending" in t_low:
                norm_task = "Approval Pending"
            else:
                norm_task = "JMS To Be Validate"

            # Resolve owner queue ('Project Manager' vs 'Commercial Manager')
            pw_clean = str(pending_with or "").strip()
            pw_low = pw_clean.lower()
            if norm_task == "JMS To Be Process":
                pending_with = "Commercial Manager"
            elif norm_task == "Approval Pending":
                pending_with = "Project Manager"
            elif norm_task == "JMS To Be Validate":
                if "commercial" in pw_low:
                    pending_with = "Commercial Manager"
                elif "project" in pw_low or is_completed_with_jms:
                    pending_with = "Project Manager"
                else:
                    pending_with = "Commercial Manager"

            if po_date:
                date_str = po_date.strftime("%d/%m/%Y")
            elif first_created_at:
                date_str = first_created_at.strftime("%d/%m/%Y")
            else:
                date_str = today.strftime("%d/%m/%Y")

            if completion_date:
                end_d = completion_date.date() if isinstance(completion_date, datetime) else completion_date
                ageing_str = f"{max(0, (today - end_d).days)} Days"
            else:
                ageing_str = "0 Days"

            raw_amt = float(total_amount or 0)
            items.append({
                "id": f"prj-{project_id}" if project_id else f"po-{first_po_id}",
                "customerName": customer_name or "",
                "date": date_str,
                "poNo": po_no or "",
                "projectId": project_code or "",
                "siteId": site_id or "",
                "siteName": site_name or "",
                "projectType": project_type or "",
                "subProjectType": sub_project_type or "",
                "poType": po_type or "",
                "poRevNo": str(po_revision_number).strip() if po_revision_number is not None and str(po_revision_number).strip() != "" else "0",
                "supportRequired": support_required or "",
                "pendingWith": pending_with or "",
                "remarks": remarks or "",
                "task": norm_task,
                "ageing": ageing_str,
                "rawAmount": raw_amt,
                "lineCount": int(line_count or 0),
            })

        return {"items": items, "total": len(items)}

    def get_po_amend_projects_list(self) -> CommercialProjectListResponse:



        """



        Fetch real project records from `telecom_project` in `Nexus_Project DB` for the PO Amend worklist.



        """



        projects = self.db.query(TelecomProject).order_by(TelecomProject.project_id.asc()).all()

        # Pre-index POs that have explicitly routed PO Amend line items (PO Qty - JMS Qty < 0)
        routed_amend_pos = set()
        amend_line_rows = self.db.query(
            TelecomIndusPo.po_no,
            TelecomIndusPo.site_id,
            TelecomIndusPo.po_amendment_type,
            TelecomIndusPo.po_qty,
            TelecomIndusPo.jms_qty
        ).filter(
            TelecomIndusPo.po_amendment_type.in_([
                "To Be Submit", "To be submit", "PO Amend to be submit",
                "Change QTY", "Approval Pending", "Pending with Indus", "Rejected",
                "Additional Item", "Project Added"
            ])
        ).all()
        for l_po, l_site, l_type, l_po_qty, l_jms_qty in amend_line_rows:
            if not l_po:
                continue
            pq = float(l_po_qty or 0)
            jq = float(l_jms_qty if l_jms_qty is not None else pq)
            lt_low = str(l_type or "").strip().lower()
            if (pq - jq) < 0 or lt_low in ("additional item", "project added"):
                routed_amend_pos.add((l_po.strip().lower(), (l_site or "").strip().lower()))
                routed_amend_pos.add((l_po.strip().lower(), ""))

        items: List[CommercialProjectItem] = []



        today = date.today()







        for p in projects:



            date_str = ""



            ageing_str = "0 Days"



            if p.po_date:



                date_str = p.po_date.strftime("%d/%m/%Y")



            elif p.created_at:



                date_str = p.created_at.strftime("%d/%m/%Y")







            # Calculate ageing as max(0, current date - project end date) in calendar days



            end_date = p.po_amendment_completion_date or p.completion_date



            if end_date:



                if isinstance(end_date, datetime):



                    end_date = end_date.date()



                days_diff = (today - end_date).days



                ageing_days = max(0, days_diff)



                ageing_str = f"{ageing_days} Days"



            else:



                ageing_str = "0 Days"







            completion_date_str = p.po_amendment_completion_date.strftime("%d/%m/%Y") if p.po_amendment_completion_date else (p.completion_date.strftime("%d/%m/%Y") if p.completion_date else None)







            task_raw = (p.current_task or "").strip()
            t_low = task_raw.lower()

            # Exclude rows routed to WCC, Invoice, Receivable, or still in JMS / New Project
            if (
                not t_low
                or t_low in ["wcc to be submit", "wcc to be raise", "wcc approved", "invoice to be submit", "invoice to be raise", "moved to receivable", "receivable", "completed"]
                or t_low.startswith("jms")
                or p.wcc_approved_date is not None
                or bool(p.receipt_no)
            ):
                continue

            po_key = (p.po_no or "").strip().lower()
            site_key = (p.site_id or "").strip().lower()
            has_routed_amend_lines = (po_key, site_key) in routed_amend_pos or (po_key, "") in routed_amend_pos
            has_amend_ref = bool(p.po_amendment_ref_id or p.po_reference_number)
            has_wcc_started = bool(p.wcc_no or p.wcc_submission_date)

            explicit_amend_tasks = {
                "to be submit",
                "po amend to be submit",
                "po to be amend",
                "amend requested",
                "wcc to be submit / to be submit",
                "wcc to be submit / po amend to be submit",
                "wcc to be raise / po to be amend",
            }
            is_po_amend_member = (
                t_low in explicit_amend_tasks
                or (t_low in ["pending with indus", "approval pending", "rejected"] and (has_amend_ref or has_routed_amend_lines) and not has_wcc_started)
            )
            if not is_po_amend_member:
                continue

            if t_low in ["pending with indus", "approval pending"]:
                task_display = "Approval Pending"
            elif t_low == "rejected":
                task_display = "Rejected"
            elif p.po_amendment_completion_status:
                task_display = f"Amendment {p.po_amendment_completion_status}"
            elif "approved" in t_low or "completed" in t_low:
                task_display = task_raw
            else:
                task_display = "To Be Submit"

            # PO Status column strictly contains only 'Open' or 'Closed' (linked to telecom_project.po_status)
            raw_po_st = str(p.po_status or "").strip().lower()
            status_display = "Closed" if raw_po_st in ("closed", "finally closed") else "Open"

            # Compute PO Amend total amount from telecom_indus_po line items for this PO/site
            amend_amt_val = 0.0
            try:
                po_lines_for_amt = self.db.query(TelecomIndusPo).filter(
                    func.lower(func.trim(TelecomIndusPo.po_no)) == po_key
                )
                if site_key:
                    po_lines_for_amt = po_lines_for_amt.filter(
                        func.lower(func.trim(TelecomIndusPo.site_id)) == site_key
                    )
                for li_a in po_lines_for_amt.all():
                    raw_at = str(li_a.po_amendment_type or "").strip().lower()
                    if raw_at in ("wcc to be submit", "wcc to be raise"):
                        continue
                    lr = float(li_a.po_rate or 0)
                    lpq = float(li_a.po_qty or 0)
                    ljq = float(li_a.jms_qty if li_a.jms_qty is not None else lpq)
                    ldiff = lpq - ljq
                    is_add_li = (raw_at in ("project added", "additional item", "additional")) or (not str(li_a.line_number or "").strip() and lpq == 0)
                    if not (is_add_li or ldiff < 0 or raw_at in ("change qty", "po amend to be submit", "to be submit", "approval pending", "pending with indus", "rejected")):
                        continue
                    aq = float(li_a.po_amendment_qty) if (li_a.po_amendment_qty is not None and float(li_a.po_amendment_qty) > 0) else (ljq if is_add_li else (abs(ldiff) if ldiff < 0 else ljq))
                    amend_amt_val += lr * aq
            except Exception:
                amend_amt_val = float(p.po_amount or 0)
            if amend_amt_val <= 0 and p.po_amount is not None:
                amend_amt_val = float(p.po_amount)

            formatted_amount = f"{amend_amt_val:,.2f}"







            items.append(CommercialProjectItem(



                id=f"prj-{p.project_id}",



                customerName=p.customer_name or "",



                date=date_str,



                poNo=p.po_no or "",



                projectId=p.project_code or f"PRJ-{p.project_id}",



                siteId=p.site_id or "",



                siteName=p.site_name or "",



                projectType=p.project_type or "",



                subProjectType=p.sub_project_type or "",



                poType=p.po_type or "Opex",



                poAmount=amend_amt_val,



                ageing=ageing_str,



                task=task_display,



                raBill=bool(p.ra_bill),



                selected=False,



                poRevNo=p.po_revision_number,



                poAmendmentRefId=p.po_amendment_ref_id or p.po_reference_number,



                poAmendmentCompletionDate=completion_date_str,



                poAmendmentCompletionStatus=p.po_amendment_completion_status,



                poStatus=status_display,



                amount=formatted_amount



            ))







        return CommercialProjectListResponse(items=items, total=len(items))







    def get_wcc_projects_list(self) -> CommercialProjectListResponse:



        """



        Fetch real project records from `telecom_project` in `Nexus_Project DB` for the WCC worklist.



        """



        projects = self.db.query(TelecomProject).order_by(TelecomProject.project_id.asc()).all()

        # Pre-index POs that have explicitly routed WCC line items (PO Qty - JMS Qty >= 0)
        routed_wcc_pos = set()
        wcc_line_rows = self.db.query(
            TelecomIndusPo.po_no,
            TelecomIndusPo.site_id,
            TelecomIndusPo.po_amendment_type,
            TelecomIndusPo.po_qty,
            TelecomIndusPo.jms_qty
        ).filter(
            TelecomIndusPo.po_amendment_type.in_([
                "WCC to be submit", "WCC to be raise", "Approval Pending", "Rejected"
            ])
        ).all()
        for l_po, l_site, l_type, l_po_qty, l_jms_qty in wcc_line_rows:
            if not l_po:
                continue
            pq = float(l_po_qty or 0)
            jq = float(l_jms_qty if l_jms_qty is not None else pq)
            if (pq - jq) >= 0:
                routed_wcc_pos.add((l_po.strip().lower(), (l_site or "").strip().lower()))
                routed_wcc_pos.add((l_po.strip().lower(), ""))

        items: List[CommercialProjectItem] = []



        today = date.today()







        for p in projects:



            date_str = ""



            ageing_str = "0 Days"



            if p.po_date:



                date_str = p.po_date.strftime("%d/%m/%Y")



            elif p.created_at:



                date_str = p.created_at.strftime("%d/%m/%Y")







            end_date = p.wcc_submission_date or p.completion_date



            if end_date:



                if isinstance(end_date, datetime):



                    end_date = end_date.date()



                days_diff = (today - end_date).days



                ageing_days = max(0, days_diff)



                ageing_str = f"{ageing_days} Days"







            task_raw = (p.current_task or "").strip()
            t_low = task_raw.lower()

            if (
                not t_low
                or t_low in ["wcc approved", "to be submit", "invoice to be submit", "invoice to be raise", "moved to receivable", "receivable", "completed", "po amend to be submit", "po to be amend", "amend requested"]
                or t_low.startswith("jms")
                or p.wcc_approved_date is not None
                or bool(p.receipt_no)
            ):
                continue

            po_key = (p.po_no or "").strip().lower()
            site_key = (p.site_id or "").strip().lower()
            has_routed_wcc_lines = (po_key, site_key) in routed_wcc_pos or (po_key, "") in routed_wcc_pos
            has_wcc_started = bool(p.wcc_no or p.wcc_submission_date)
            has_amend_only = bool(p.po_amendment_ref_id or p.po_reference_number) and not has_wcc_started

            explicit_wcc_tasks = {
                "wcc to be submit",
                "wcc to be raise",
                "wcc to be submit / to be submit",
                "wcc to be submit / po amend to be submit",
                "wcc to be raise / po to be amend",
                "amend approved",
                "amendment approved",
            }
            is_wcc_member = (
                t_low in explicit_wcc_tasks
                or (t_low in ["pending with indus", "approval pending", "rejected"] and (has_wcc_started or (has_routed_wcc_lines and not has_amend_only)))
            )
            if not is_wcc_member:
                continue

            if t_low in ["pending with indus", "approval pending"]:
                if has_amend_only:
                    continue
                task_display = "Approval Pending"
                status_display = "Under Review"
            elif t_low == "rejected":
                task_display = "Rejected"
                status_display = "Rejected"
            elif t_low in ["amend approved", "amendment approved"]:
                task_display = "WCC to be submit"
                status_display = "WCC Requested"
            elif "approved" in t_low or "completed" in t_low:
                task_display = task_raw
                status_display = "Approved"
            else:
                task_display = "WCC to be submit"
                status_display = p.po_status or "WCC Requested"







            amt_val = float(p.wcc_amount) if p.wcc_amount is not None else (float(p.po_amount) if p.po_amount is not None else 0.0)



            formatted_amount = f"₹ {amt_val:,.2f}"







            items.append(CommercialProjectItem(



                id=f"prj-{p.project_id}",



                customerName=p.customer_name or "",



                date=date_str,



                poNo=p.po_no or "",



                projectId=p.project_code or f"PRJ-{p.project_id}",



                siteId=p.site_id or "",



                siteName=p.site_name or "",



                projectType=p.project_type or "",



                subProjectType=p.sub_project_type or "",



                poType=p.po_type or "Opex",



                poAmount=amt_val,



                ageing=ageing_str,



                task=task_display,



                raBill=bool(p.ra_bill),



                selected=False,



                poRevNo=p.po_revision_number,



                poStatus=status_display,



                amount=formatted_amount,



                wccNo=p.wcc_no,



                wccDate=p.wcc_date.strftime("%d/%m/%Y") if p.wcc_date else None,



                submissionDate=p.wcc_submission_date.strftime("%d/%m/%Y") if p.wcc_submission_date else None,



                wccSubmissionDate=p.wcc_submission_date.strftime("%d/%m/%Y") if p.wcc_submission_date else None,



                approvedDate=p.wcc_approved_date.strftime("%d/%m/%Y") if p.wcc_approved_date else None,



                wccApprovedDate=p.wcc_approved_date.strftime("%d/%m/%Y") if p.wcc_approved_date else None,



                wccAmount=float(p.wcc_amount) if p.wcc_amount is not None else None,



                receiptNo=p.receipt_no,



                receiptDate=p.receipt_date.strftime("%d/%m/%Y") if p.receipt_date else None,



                ersNo=p.ers_no



            ))







        return CommercialProjectListResponse(items=items, total=len(items))







    def get_po_to_be_open_projects_list(self) -> CommercialPoToBeOpenListResponse:



        """



        Retrieve PO records eligible for 'PO To Be Open' satisfying ALL 3 conditions:



        1. PO status must be 'Closed' or 'Finally Closed' (case-insensitive, trimmed).



        2. WCC must not have been raised against that PO (wcc_no is null/empty,



           wcc_submission_date is null, and wcc_approved_date is null).



        3. Expense records must be available and linked to the corresponding PO in `project_expenses`,



           with spent amount calculated from SUM(COALESCE(ProjectExpense.amount, 0)) > 0.



        Grouped by PO to avoid duplicate PO rows when multiple expense records exist.



        """



        # Match expenses linked by po_no OR site_id with spent amount > 0
        all_exps = self.db.query(
            ProjectExpense.po_no,
            ProjectExpense.site_id,
            ProjectExpense.amount,
        ).all()
        exp_sum_by_po: Dict[str, float] = {}
        exp_sum_by_site: Dict[str, float] = {}
        for e_po, e_sid, e_amt in all_exps:
            val = float(e_amt or 0)
            if val <= 0:
                continue
            epk = str(e_po or "").strip().lower()
            esk = str(e_sid or "").strip().lower()
            if epk:
                exp_sum_by_po[epk] = exp_sum_by_po.get(epk, 0.0) + val
            if esk:
                exp_sum_by_site[esk] = exp_sum_by_site.get(esk, 0.0) + val

        closed_no_wcc_projects = (
            self.db.query(TelecomProject)
            .filter(
                func.trim(func.lower(TelecomProject.po_status)).in_(["closed", "finally closed"]),
                or_(TelecomProject.wcc_no.is_(None), func.trim(TelecomProject.wcc_no) == ""),
                TelecomProject.wcc_submission_date.is_(None),
                TelecomProject.wcc_approved_date.is_(None),
            )
            .order_by(TelecomProject.project_id.asc())
            .all()
        )

        rows = []
        for proj in closed_no_wcc_projects:
            t_low = str(proj.current_task or "").strip().lower()
            if any(k in t_low for k in ("wcc", "invoice", "receivable")):
                continue
            pk = str(proj.po_no or "").strip().lower()
            sk = str(proj.site_id or "").strip().lower()
            spent = exp_sum_by_po.get(pk, 0.0)
            if spent <= 0 and sk:
                spent = exp_sum_by_site.get(sk, 0.0)
            if spent > 0:
                rows.append((proj, spent))



        items: List[CommercialPoToBeOpenItem] = []







        for proj, spent_amount in rows:



            raw_amt = float(spent_amount) if spent_amount is not None else 0.0







            # Format spent amount in Indian currency format (e.g. 85,000.00)



            s_val = f"{raw_amt:.2f}"



            parts = s_val.split(".")



            int_p, dec_p = parts[0], parts[1]



            if len(int_p) > 3:



                last3 = int_p[-3:]



                rem = int_p[:-3]



                groups = []



                while len(rem) > 2:



                    groups.insert(0, rem[-2:])



                    rem = rem[:-2]



                if rem:



                    groups.insert(0, rem)



                groups.append(last3)



                formatted_int = ",".join(groups)



            else:



                formatted_int = int_p



            formatted_expense = f"{formatted_int}.{dec_p}"







            items.append(CommercialPoToBeOpenItem(



                id=f"ptbo-{proj.project_id}",



                poNo=proj.po_no or "",



                projectId=proj.project_code or f"PRJ-{proj.project_id}",



                siteId=proj.site_id or "",



                siteName=proj.site_name or "",



                projectType=proj.project_type or "",



                subProjectType=proj.sub_project_type or "",



                expenseAmount=formatted_expense,



                rawExpenseAmount=raw_amt,



                poStatus=proj.po_status or ""



            ))







        return CommercialPoToBeOpenListResponse(items=items, total=len(items))







    def process_po_amend_bulk_upload(self, file_content: bytes, filename: str = "") -> CommercialBulkUploadResponse:



        """



        Validate and bulk update PO Amendment fields into PostgreSQL `telecom_project` table in `Nexus_Project DB`.



        Matches Customer + PO No + Site Name against existing records.



        Updates PO Rev No, PO Amendment Completion Date, PO Amendment Completion Status.



        Does not insert duplicate projects or POs. Uses proper transactions and reports row-level errors.



        """



        if not file_content:



            raise HTTPException(



                status_code=status.HTTP_400_BAD_REQUEST,



                detail="Uploaded file is empty."



            )







        filename_lower = (filename or "").lower()



        is_csv = filename_lower.endswith(".csv")







        raw_headers: List[str] = []



        rows_data: List[Tuple[int, List[Any]]] = []







        if is_csv or (not filename_lower.endswith(".xlsx") and not filename_lower.endswith(".xls")):



            try:



                try:



                    text_content = file_content.decode("utf-8-sig")



                except UnicodeDecodeError:



                    text_content = file_content.decode("latin-1")



                



                reader = list(csv.reader(io.StringIO(text_content)))



                if not reader:



                    raise HTTPException(



                        status_code=status.HTTP_400_BAD_REQUEST,



                        detail="The CSV file is empty."



                    )



                raw_headers = [str(col).strip() for col in reader[0] if str(col).strip()]



                for row_idx, r_vals in enumerate(reader[1:], 2):



                    rows_data.append((row_idx, r_vals))



            except HTTPException:



                raise



            except Exception as e:



                try:



                    wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True)



                    sheet = wb["PO Amendment"] if "PO Amendment" in wb.sheetnames else wb.active



                    for col_idx in range(1, sheet.max_column + 1):



                        val = sheet.cell(1, col_idx).value



                        if val is not None and str(val).strip():



                            raw_headers.append(str(val).strip())



                    for r_idx in range(2, sheet.max_row + 1):



                        r_vals = [sheet.cell(r_idx, c).value for c in range(1, len(raw_headers) + 1)]



                        rows_data.append((r_idx, r_vals))



                except Exception:



                    raise HTTPException(



                        status_code=status.HTTP_400_BAD_REQUEST,



                        detail=f"Failed to parse uploaded file: {str(e)}"



                    )



        else:



            try:



                wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True)



            except Exception as e:



                raise HTTPException(



                    status_code=status.HTTP_400_BAD_REQUEST,



                    detail=f"Invalid Excel workbook or corrupted file: {str(e)}"



                )



            sheet = wb["PO Amendment"] if "PO Amendment" in wb.sheetnames else wb.active



            if sheet is None:



                raise HTTPException(



                    status_code=status.HTTP_400_BAD_REQUEST,



                    detail="The workbook does not contain an active worksheet."



                )



            for col_idx in range(1, sheet.max_column + 1):



                val = sheet.cell(1, col_idx).value



                if val is not None and str(val).strip():



                    raw_headers.append(str(val).strip())



                else:



                    break



            for r_idx in range(2, sheet.max_row + 1):



                r_vals = [sheet.cell(r_idx, c).value for c in range(1, len(raw_headers) + 1)]



                rows_data.append((r_idx, r_vals))







        norm_headers = [_normalize_header(h) for h in raw_headers]







        required_headers = [



            ("customer", "Customer"),



            ("pono", "PO No"),



            ("sitename", "Site Name"),



            ("rev", "PO Rev No"),



            ("date", "PO Amendment Completion Date"),



            ("status", "PO Amendment Completion Status")



        ]







        missing_headers = [label for key, label in required_headers if not any(key in nh for nh in norm_headers)]



        if missing_headers:



            raise HTTPException(



                status_code=status.HTTP_400_BAD_REQUEST,



                detail=f"Invalid PO Amendment template. Missing required headers: {', '.join(missing_headers)}. Expected headers: Customer, PO No, Site Name, PO Rev No, PO Amendment Completion Date, PO Amendment Completion Status."



            )







        def get_col_index(key: str) -> Optional[int]:



            needle = _normalize_header(key)



            for idx, nh in enumerate(norm_headers):



                if needle in nh or nh in needle:



                    return idx



            return None







        idx_customer = get_col_index("customer")



        idx_pono = get_col_index("pono")



        idx_sitename = get_col_index("sitename")



        idx_revno = get_col_index("rev")



        idx_comp_date = get_col_index("date")



        idx_comp_status = get_col_index("status")







        row_errors: List[str] = []



        updates_to_apply: List[Dict[str, Any]] = []



        seen_keys: Set[Tuple[str, str, str]] = set()







        total_evaluated_rows = 0







        for row_idx, r_vals in rows_data:



            if not any(v is not None and str(v).strip() for v in r_vals):



                continue







            total_evaluated_rows += 1







            def val_at(idx: Optional[int]) -> Any:



                if idx is not None and idx < len(r_vals):



                    return r_vals[idx]



                return None







            customer_raw = val_at(idx_customer)



            customer = str(customer_raw).strip() if customer_raw is not None else ""







            po_no_raw = val_at(idx_pono)



            po_no = str(po_no_raw).strip() if po_no_raw is not None else ""







            site_name_raw = val_at(idx_sitename)



            site_name = str(site_name_raw).strip() if site_name_raw is not None else ""







            po_rev_no_raw = val_at(idx_revno)



            po_rev_no = str(po_rev_no_raw).strip() if po_rev_no_raw is not None else ""







            comp_date_raw = val_at(idx_comp_date)



            parsed_date = _parse_date(comp_date_raw)







            comp_status_raw = val_at(idx_comp_status)



            comp_status = str(comp_status_raw).strip() if comp_status_raw is not None else ""







            has_error = False



            if not customer:



                row_errors.append(f"Row {row_idx}: Customer name is required.")



                has_error = True



            if not po_no:



                row_errors.append(f"Row {row_idx}: PO No is required.")



                has_error = True



            if not site_name:



                row_errors.append(f"Row {row_idx}: Site Name is required.")



                has_error = True



            if not po_rev_no:



                row_errors.append(f"Row {row_idx}: PO Rev No is required.")



                has_error = True



            elif len(po_rev_no) > 50:



                row_errors.append(f"Row {row_idx}: PO Rev No '{po_rev_no}' exceeds 50 characters.")



                has_error = True



            



            if parsed_date is None:



                row_errors.append(f"Row {row_idx}: Invalid or missing PO Amendment Completion Date '{comp_date_raw or ''}'. Expected valid date format (DD/MM/YYYY or YYYY-MM-DD).")



                has_error = True







            if not comp_status:



                row_errors.append(f"Row {row_idx}: PO Amendment Completion Status is required.")



                has_error = True



            elif len(comp_status) > 50:



                row_errors.append(f"Row {row_idx}: PO Amendment Completion Status '{comp_status}' exceeds 50 characters.")



                has_error = True







            if has_error:



                continue







            match_key = (customer.lower(), po_no.lower(), site_name.lower())



            if match_key in seen_keys:



                row_errors.append(f"Row {row_idx}: Duplicate record for Customer '{customer}', PO No '{po_no}', Site Name '{site_name}' within uploaded file.")



                continue



            seen_keys.add(match_key)







            # Match Customer + PO No + Site Name against existing records



            matched_project = self.db.query(TelecomProject).filter(



                func.lower(TelecomProject.customer_name) == customer.lower(),



                TelecomProject.po_no == po_no,



                func.lower(TelecomProject.site_name) == site_name.lower()



            ).first()







            if not matched_project:



                row_errors.append(f"Row {row_idx}: No matching project found in telecom_project for Customer '{customer}', PO No '{po_no}', Site Name '{site_name}'.")



                continue







            updates_to_apply.append({



                "project": matched_project,



                "po_rev_no": po_rev_no,



                "completion_date": parsed_date,



                "completion_status": comp_status



            })







        if total_evaluated_rows == 0:



            raise HTTPException(



                status_code=status.HTTP_400_BAD_REQUEST,



                detail="No data rows found in uploaded file."



            )







        if updates_to_apply:



            try:



                for item in updates_to_apply:



                    proj = item["project"]



                    proj.po_revision_number = item["po_rev_no"]



                    proj.po_amendment_completion_date = item["completion_date"]



                    proj.po_amendment_completion_status = item["completion_status"]



                    if item["completion_status"].lower() in ["completed", "approved"]:



                        proj.po_status = "Amended"



                        proj.current_task = f"Amendment {item['completion_status']}"



                self.db.commit()



            except Exception as e:



                self.db.rollback()



                raise HTTPException(



                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,



                    detail=f"Database transaction failed: {str(e)}"



                )







        imported_count = len(updates_to_apply)



        error_count = len(row_errors)



        is_success = imported_count > 0







        summary_msg = f"Bulk upload processed: {imported_count} updated successfully, {error_count} row errors."







        return CommercialBulkUploadResponse(



            success=is_success,



            message=summary_msg,



            imported_count=imported_count,



            total_count=total_evaluated_rows,



            error_count=error_count,



            errors=row_errors



        )



    def get_project_expenses(self, po_no: Optional[str] = None, site_id: Optional[str] = None, master_db: Optional[Session] = None) -> List[Dict[str, Any]]:

        """

        Retrieves expenses from `project_expenses` table linked by `po_no` and/or `site_id`.

        """

        def _fmt_curr(val):

            if val is None:

                return "0.00"

            v = float(val)

            s, *d = f"{v:.2f}".split(".")

            dec = "." + d[0] if d else ".00"

            if len(s) <= 3:

                return s + dec

            last3 = s[-3:]

            rest = s[:-3]

            res = []

            while len(rest) > 2:

                res.append(rest[-2:])

                rest = rest[:-2]

            if rest:

                res.append(rest)

            res.reverse()

            return ",".join(res) + "," + last3 + dec



        query = self.db.query(ProjectExpense)

        if po_no and site_id:

            query = query.filter(or_(ProjectExpense.po_no == str(po_no).strip(), ProjectExpense.site_id == str(site_id).strip()))

        elif po_no:

            query = query.filter(ProjectExpense.po_no == str(po_no).strip())

        elif site_id:

            query = query.filter(ProjectExpense.site_id == str(site_id).strip())



        query = query.order_by(ProjectExpense.request_date.desc().nullslast(), ProjectExpense.expense_management_id.desc())

        expenses = query.all()

        # Build TelecomProject lookup for site_name & sub_project_type
        proj_by_po = {}
        proj_by_site = {}
        try:
            po_nos_all = list({str(e.po_no).strip() for e in expenses if e.po_no and str(e.po_no).strip()})
            site_ids_all = list({str(e.site_id).strip() for e in expenses if e.site_id and str(e.site_id).strip()})
            if po_nos_all or site_ids_all:
                conds = []
                if po_nos_all:
                    conds.append(TelecomProject.po_no.in_(po_nos_all))
                if site_ids_all:
                    conds.append(TelecomProject.site_id.in_(site_ids_all))
                for prj in self.db.query(
                    TelecomProject.po_no,
                    TelecomProject.site_id,
                    TelecomProject.site_name,
                    TelecomProject.sub_project_type,
                ).filter(or_(*conds)).all():
                    pno = str(prj.po_no or "").strip()
                    sid = str(prj.site_id or "").strip()
                    info = (str(prj.site_name or "").strip(), str(prj.sub_project_type or "").strip(), sid)
                    if pno and pno not in proj_by_po:
                        proj_by_po[pno] = info
                    if sid and sid not in proj_by_site:
                        proj_by_site[sid] = info
        except Exception:
            pass

        site_name_by_id = {}
        try:
            from app.models.indus_site import IndusCustomerSite
            site_ids_all = list({str(e.site_id).strip() for e in expenses if e.site_id and str(e.site_id).strip()})
            if site_ids_all:
                for sr in self.db.query(IndusCustomerSite.site_id, IndusCustomerSite.site_name).filter(IndusCustomerSite.site_id.in_(site_ids_all)).all():
                    sid = str(sr.site_id or "").strip()
                    sname = str(sr.site_name or "").strip()
                    if sid and sname and sid not in site_name_by_id:
                        site_name_by_id[sid] = sname
        except Exception:
            pass

        # Build Master DB employee name lookup by designation for Expense Status column
        emp_by_role: Dict[str, str] = {}
        _opened_emp_mdb = False
        _emp_mdb = master_db
        try:
            if _emp_mdb is None:
                from app.db.session import SessionLocal
                _emp_mdb = SessionLocal()
                _opened_emp_mdb = True
            from app.models.employee import CompanyEmployee
            for emp_name, emp_desig, emp_st in _emp_mdb.query(
                CompanyEmployee.employee_name,
                CompanyEmployee.designation,
                CompanyEmployee.status,
            ).all():
                if emp_st and str(emp_st).strip().lower() == "inactive":
                    continue
                nm = str(emp_name or "").strip()
                dg = str(emp_desig or "").strip().lower()
                if not nm or not dg:
                    continue
                if "project manager" in dg:
                    emp_by_role.setdefault("project_manager", nm)
                elif "account" in dg:
                    emp_by_role.setdefault("accounts_manager", nm)
                elif "master" in dg or dg == "manager":
                    emp_by_role.setdefault("master", nm)
                elif "supervisor" in dg:
                    emp_by_role.setdefault("supervisor", nm)
        except Exception:
            pass
        finally:
            if _opened_emp_mdb and _emp_mdb is not None:
                try:
                    _emp_mdb.close()
                except Exception:
                    pass

        def _resolve_expense_status_employee(raw_st: str, trans_v: float, pay_v: float) -> str:
            sl = str(raw_st or "").strip().lower()
            if sl in ("transferred", "completed", "paid") or (trans_v > 0 and pay_v <= 0.005):
                return "Transferred"
            if sl in ("submitted to master", "master pending", "approved") or "master" in sl:
                return emp_by_role.get("master") or emp_by_role.get("project_manager") or ""
            if sl in ("master approved", "accounts pending") or "account" in sl:
                return emp_by_role.get("accounts_manager") or emp_by_role.get("master") or ""
            return emp_by_role.get("project_manager") or ""

        # Build Master GST rate lookup by item code (with name/description fallback)
        gst_by_code = {}
        gst_by_name = {}
        po_item_codes = {}
        try:
            from app.models.indus_gbpa import IndusCustomerGbpa
            from app.models.expense import CompanyExpense
            from app.models.product import CompanyProduct

            for r in self.db.query(
                IndusCustomerGbpa.item_code,
                IndusCustomerGbpa.item_name,
                IndusCustomerGbpa.item_description,
                IndusCustomerGbpa.gst_rate,
            ).all():
                if r.gst_rate is None:
                    continue
                rate_val = float(r.gst_rate)
                if r.item_code and str(r.item_code).strip():
                    gst_by_code[str(r.item_code).strip().lower()] = rate_val
                if r.item_name and str(r.item_name).strip():
                    gst_by_name[str(r.item_name).strip().lower()] = rate_val
                if r.item_description and str(r.item_description).strip():
                    gst_by_name[str(r.item_description).strip().lower()] = rate_val

            for r in self.db.query(
                CompanyExpense.expense_code,
                CompanyExpense.expense_name,
                CompanyExpense.expense_description,
                CompanyExpense.gst_rate,
            ).all():
                if r.gst_rate is None:
                    continue
                rate_val = float(r.gst_rate)
                if r.expense_code and str(r.expense_code).strip():
                    gst_by_code.setdefault(str(r.expense_code).strip().lower(), rate_val)
                if r.expense_name and str(r.expense_name).strip():
                    gst_by_name.setdefault(str(r.expense_name).strip().lower(), rate_val)
                if r.expense_description and str(r.expense_description).strip():
                    gst_by_name.setdefault(str(r.expense_description).strip().lower(), rate_val)

            for r in self.db.query(
                CompanyProduct.material_code,
                CompanyProduct.product_name,
                CompanyProduct.material_description,
                CompanyProduct.gst_rate,
            ).all():
                if r.gst_rate is None:
                    continue
                rate_val = float(r.gst_rate)
                if r.material_code and str(r.material_code).strip():
                    gst_by_code.setdefault(str(r.material_code).strip().lower(), rate_val)
                if r.product_name and str(r.product_name).strip():
                    gst_by_name.setdefault(str(r.product_name).strip().lower(), rate_val)
                if r.material_description and str(r.material_description).strip():
                    gst_by_name.setdefault(str(r.material_description).strip().lower(), rate_val)

            po_nos = list({str(e.po_no).strip() for e in expenses if e.po_no and str(e.po_no).strip()})
            if po_nos:
                for pr in self.db.query(
                    TelecomIndusPo.po_no,
                    TelecomIndusPo.item_code,
                    TelecomIndusPo.item_description,
                ).filter(TelecomIndusPo.po_no.in_(po_nos)).all():
                    pno = str(pr.po_no or "").strip()
                    icode = str(pr.item_code or "").strip().lower()
                    idesc = str(pr.item_description or "").strip().lower()
                    if pno and icode:
                        po_item_codes.setdefault(pno, []).append((icode, idesc))
        except Exception:
            pass

        def _resolve_gst_rate(exp_obj) -> float:
            is_gst_on = bool(exp_obj.gst or exp_obj.gst_expense)
            if not is_gst_on:
                return 0.0
            candidates = [
                str(getattr(exp_obj, "expense_name", "") or "").strip().lower(),
                str(getattr(exp_obj, "expense_description", "") or "").strip().lower(),
            ]
            for c in candidates:
                if c and c in gst_by_code:
                    return gst_by_code[c]
            # Check PO line item_code linked to this expense
            pno = str(getattr(exp_obj, "po_no", "") or "").strip()
            if pno and pno in po_item_codes:
                for icode, idesc in po_item_codes[pno]:
                    if icode in gst_by_code and (not idesc or any(c and (c in idesc or idesc in c) for c in candidates)):
                        return gst_by_code[icode]
                for icode, _ in po_item_codes[pno]:
                    if icode in gst_by_code:
                        return gst_by_code[icode]
            for c in candidates:
                if c and c in gst_by_name:
                    return gst_by_name[c]
            return 18.0

        results = []

        for exp in expenses:

            req_amt = float(exp.amount or 0)

            appr_amt = float(exp.approved_amount if exp.approved_amount is not None else req_amt)

            trans_amt = float(exp.transferred_amount if exp.transferred_amount is not None else 0)

            pay_amt = float(exp.payable_amount if exp.payable_amount is not None else 0)

            exp_qty = float(exp.qty) if exp.qty is not None else 1.0

            exp_rate = float(exp.rate) if exp.rate is not None else (appr_amt / exp_qty if exp_qty else appr_amt)

            resolved_gst_rate = _resolve_gst_rate(exp)

            pno_key = str(exp.po_no or "").strip()
            sid_key = str(exp.site_id or "").strip()
            p_info = proj_by_po.get(pno_key) or proj_by_site.get(sid_key) or ("", "", "")
            resolved_site_id = sid_key or (p_info[2] if len(p_info) > 2 else "")
            resolved_site_name = p_info[0] or site_name_by_id.get(resolved_site_id, "")
            resolved_sub_project_type = p_info[1] or ""

            results.append({

                "id": f"exp-{exp.expense_management_id}",

                "expenseId": exp.expense_management_id,

                "poNo": exp.po_no or "",

                "siteId": resolved_site_id,

                "siteName": resolved_site_name,

                "subProjectType": resolved_sub_project_type,

                "requestNumber": exp.request_number or "",

                "requestDate": exp.request_date.strftime("%d-%m-%Y") if exp.request_date else "",

                "requestBy": exp.request_by or "",

                "expenseType": exp.expense_type or exp.expense_head or exp.expense_name or "Operational Expenses",

                "expenseHead": exp.expense_head or "",

                "expenseName": exp.expense_name or "",

                "expenseDescription": exp.expense_description or "",

                "qty": exp_qty,

                "rate": exp_rate,

                "uom": exp.uom or "Nos",

                "rateApproved": appr_amt,

                "formatted_qty": f"{exp_qty:.2f}",

                "formatted_rate": _fmt_curr(exp_rate),

                "request": _fmt_curr(req_amt),

                "approved": _fmt_curr(appr_amt),

                "transferred": _fmt_curr(trans_amt),

                "payable": _fmt_curr(pay_amt),

                "raw_amount": req_amt,

                "raw_approved": appr_amt,

                "raw_transferred": trans_amt,

                "raw_payable": pay_amt,

                "transferTo": exp.transfer_to or "",

                "accountName": exp.account_name or "",

                "serviceVendorName": exp.service_vendor_name or "",

                "supplyVendorName": exp.supply_vendor_name or "",

                "gst": bool(exp.gst or exp.gst_expense),

                "gstRate": resolved_gst_rate,

                "gstNumber": exp.gst_number or "",

                "legalName": exp.legal_name or exp.gst_name or "",

                "accountNumber": exp.account_number or "",

                "bankName": exp.bank_name or "",

                "ifscCode": exp.ifsc_code or "",

                "whatsappNumber": exp.whatsapp_number or "",

                "status": exp.status or ("Completed" if pay_amt == 0 and trans_amt > 0 else "Partially Transferred" if trans_amt > 0 else "Pending"),

                "statusEmployeeName": _resolve_expense_status_employee(exp.status or "", trans_amt, pay_amt)

            })



        return results



    def get_po_line_items(self, po_no: str, query: Optional[str] = None) -> List[Dict[str, Any]]:

        """

        Retrieves Capex / Opex line items from `telecom_indus_po` for the specified `po_no`.

        """

        po_str = str(po_no).strip()

        proj = self.db.query(TelecomProject).filter(TelecomProject.po_no == po_str).first()

        po_type = proj.po_type if proj and proj.po_type else "Capex"



        q = self.db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no == po_str)

        if query:

            clean_q = str(query).strip()

            q = q.filter(TelecomIndusPo.item_description.ilike(f"%{clean_q}%"))



        q = q.order_by(TelecomIndusPo.line_number.asc())

        items = q.all()



        results = []

        for it in items:

            results.append({

                "line_number": it.line_number,

                "item_description": it.item_description,

                "uom": it.uom or "Set",

                "qty": float(it.po_qty or 0),

                "rate": float(it.po_rate or 0),

                "amount": float(it.po_amount or 0),

                "po_type": po_type

            })



        return results



    def save_project_expense(self, data: Dict[str, Any]) -> Dict[str, Any]:

        """

        Creates or updates an expense row in `project_expenses`.

        """

        exp_id = data.get("expense_management_id") or data.get("expenseId")

        if not exp_id and data.get("id"):

            str_id = str(data["id"]).replace("exp-", "")

            if str_id.isdigit():

                exp_id = int(str_id)



        target_exp = None

        if exp_id:

            try:

                target_exp = self.db.query(ProjectExpense).filter(ProjectExpense.expense_management_id == int(exp_id)).first()

            except Exception:

                target_exp = None



        req_date = None

        if data.get("request_date"):

            try:

                req_date = datetime.strptime(str(data["request_date"])[:10], "%Y-%m-%d").date()

            except Exception:

                try:

                    req_date = datetime.strptime(str(data["request_date"])[:10], "%d-%m-%Y").date()

                except Exception:

                    req_date = None



        transfer_to_val = data.get("transfer_to") or data.get("transferTo") or ""

        account_name_val = data.get("account_name") or data.get("accountName") or ""

        service_vendor_name_val = data.get("service_vendor_name") or data.get("serviceVendorName") or ""

        supply_vendor_name_val = data.get("supply_vendor_name") or data.get("supplyVendorName") or ""

        gst_val = bool(data.get("gst", False))

        gst_number_val = data.get("gst_number") or data.get("gstNumber") or ""

        legal_name_val = data.get("legal_name") or data.get("legalName") or data.get("gst_name") or ""

        account_number_val = data.get("account_number") or data.get("accountNumber") or ""

        bank_name_val = data.get("bank_name") or data.get("bankName") or ""

        ifsc_code_val = data.get("ifsc_code") or data.get("ifscCode") or ""

        whatsapp_number_val = data.get("whatsapp_number") or data.get("whatsappNumber") or ""



        if target_exp:

            if "po_no" in data and data["po_no"]:

                target_exp.po_no = data["po_no"]

            if "site_id" in data and data["site_id"]:

                target_exp.site_id = data["site_id"]

            if "qty" in data and data["qty"] is not None:

                try:

                    target_exp.qty = float(data["qty"])

                except Exception:

                    pass

            if "rate" in data and data["rate"] is not None:

                try:

                    target_exp.rate = float(data["rate"])

                except Exception:

                    pass

            if "uom" in data and data["uom"]:

                target_exp.uom = str(data["uom"])

            if "amount" in data and data["amount"] is not None:

                try:

                    target_exp.amount = float(data["amount"])

                except Exception:

                    pass
            elif "qty" in data and target_exp.rate is not None:

                try:

                    target_exp.amount = float(target_exp.qty or 1.0) * float(target_exp.rate or 0.0)

                except Exception:

                    pass

            appr_val = data.get("approved_amount") if data.get("approved_amount") is not None else (data.get("rateApproved") if data.get("rateApproved") is not None else data.get("approved"))

            if appr_val is not None:

                try:

                    if isinstance(appr_val, str):

                        appr_val = float(appr_val.replace("₹", "").replace(",", "").strip() or 0)

                    target_exp.approved_amount = float(appr_val)

                except Exception:

                    pass

            if "transferred_amount" in data and data["transferred_amount"] is not None:

                try:

                    target_exp.transferred_amount = float(data["transferred_amount"])

                except Exception:

                    pass

            if "payable_amount" in data and data["payable_amount"] is not None:

                try:

                    target_exp.payable_amount = float(data["payable_amount"])

                except Exception:

                    pass
            else:

                target_exp.payable_amount = max(0.0, float(target_exp.approved_amount if target_exp.approved_amount is not None else (target_exp.amount or 0)) - float(target_exp.transferred_amount or 0))

            if "expense_head" in data and data["expense_head"]:

                target_exp.expense_head = data["expense_head"]

            if "expense_name" in data and data["expense_name"]:

                target_exp.expense_name = data["expense_name"]

            if "expense_description" in data and data["expense_description"]:

                target_exp.expense_description = data["expense_description"]

            if "request_number" in data and data["request_number"]:

                target_exp.request_number = data["request_number"]

            if "request_by" in data and data["request_by"]:

                target_exp.request_by = data["request_by"]



            if "transfer_to" in data or "transferTo" in data:

                target_exp.transfer_to = transfer_to_val

            if "account_name" in data or "accountName" in data:

                target_exp.account_name = account_name_val

            if "service_vendor_name" in data or "serviceVendorName" in data:

                target_exp.service_vendor_name = service_vendor_name_val

            if "supply_vendor_name" in data or "supplyVendorName" in data:

                target_exp.supply_vendor_name = supply_vendor_name_val

            if "gst" in data:

                target_exp.gst = gst_val

                target_exp.gst_expense = gst_val

            if "gst_number" in data or "gstNumber" in data:

                target_exp.gst_number = gst_number_val

            if "legal_name" in data or "legalName" in data or "gst_name" in data:

                target_exp.legal_name = legal_name_val

                target_exp.gst_name = legal_name_val

            if "account_number" in data or "accountNumber" in data:

                target_exp.account_number = account_number_val

            if "bank_name" in data or "bankName" in data:

                target_exp.bank_name = bank_name_val

            if "ifsc_code" in data or "ifscCode" in data:

                target_exp.ifsc_code = ifsc_code_val

            if "whatsapp_number" in data or "whatsappNumber" in data:

                target_exp.whatsapp_number = whatsapp_number_val



            if data.get("status"):

                target_exp.status = data["status"]



            self.db.commit()

            self.db.refresh(target_exp)



            return {

                "id": f"exp-{target_exp.expense_management_id}",

                "expenseId": target_exp.expense_management_id,

                "poNo": target_exp.po_no,

                "siteId": target_exp.site_id,

                "transferTo": target_exp.transfer_to,

                "accountName": target_exp.account_name,

                "serviceVendorName": target_exp.service_vendor_name,

                "supplyVendorName": target_exp.supply_vendor_name,

                "gst": target_exp.gst,

                "gstNumber": target_exp.gst_number,

                "legalName": target_exp.legal_name,

                "qty": float(target_exp.qty) if target_exp.qty is not None else 1.0,

                "rate": float(target_exp.rate) if target_exp.rate is not None else float(target_exp.amount or 0),

                "uom": target_exp.uom or "Nos",

                "amount": float(target_exp.amount or 0),

                "approved_amount": float(target_exp.approved_amount if target_exp.approved_amount is not None else (target_exp.amount or 0)),

                "payable_amount": float(target_exp.payable_amount if target_exp.payable_amount is not None else 0),

                "status": target_exp.status

            }



        req_amt = float(data.get("amount") or (float(data.get("rate", 0)) * float(data.get("qty", 1))) or 0)

        appr_amt = float(data.get("approved_amount") if data.get("approved_amount") is not None else req_amt)

        trans_amt = float(data.get("transferred_amount") if data.get("transferred_amount") is not None else 0)

        pay_amt = float(data.get("payable_amount") if data.get("payable_amount") is not None else max(0, appr_amt - trans_amt))



        new_exp = ProjectExpense(

            company_name=data.get("company_name", "Nexus"),

            customer_name=data.get("customer_name", "Indus Towers Ltd"),

            po_no=data.get("po_no"),

            site_id=data.get("site_id"),

            request_number=data.get("request_number", f"REQ-{datetime.now().strftime('%Y%m%d%H%M%S')}"),

            request_by=data.get("request_by", "Project Manager"),

            request_date=req_date or date.today(),

            expense_head=data.get("expense_head") or data.get("expense_type", "Operational Expenses"),

            expense_name=data.get("expense_name") or data.get("item_description", ""),

            expense_description=data.get("expense_description", ""),

            expense_type=data.get("expense_type", "Operational Expenses"),

            qty=data.get("qty", 1),

            rate=data.get("rate", req_amt),

            amount=req_amt,

            approved_amount=appr_amt,

            transferred_amount=trans_amt,

            payable_amount=pay_amt,

            transfer_to=transfer_to_val,

            account_name=account_name_val,

            service_vendor_name=service_vendor_name_val,

            supply_vendor_name=supply_vendor_name_val,

            gst=gst_val,

            gst_expense=gst_val,

            gst_number=gst_number_val,

            legal_name=legal_name_val,

            gst_name=legal_name_val,

            account_number=account_number_val,

            bank_name=bank_name_val,

            ifsc_code=ifsc_code_val,

            whatsapp_number=whatsapp_number_val,

            status=data.get("status") or ("Completed" if pay_amt == 0 and trans_amt > 0 else "Partially Transferred" if trans_amt > 0 else "Pending")

        )



        self.db.add(new_exp)

        self.db.commit()

        self.db.refresh(new_exp)



        return {

            "id": f"exp-{new_exp.expense_management_id}",

            "expenseId": new_exp.expense_management_id,

            "poNo": new_exp.po_no,

            "siteId": new_exp.site_id,

            "transferTo": new_exp.transfer_to,

            "accountName": new_exp.account_name,

            "serviceVendorName": new_exp.service_vendor_name,

            "supplyVendorName": new_exp.supply_vendor_name,

            "gst": new_exp.gst,

            "gstNumber": new_exp.gst_number,

            "legalName": new_exp.legal_name,

            "status": new_exp.status

        }



    def get_project_materials(self, po_no: Optional[str] = None, site_id: Optional[str] = None, master_db: Optional[Session] = None) -> List[Dict[str, Any]]:

        """

        Retrieves materials from `project_materials` in `Nexus_Project DB`.

        Maps:

          - mir -> request_qty

          - min -> dispatched_qty

          - mrr -> mrr_qty (jms - min)

          - mrn -> mrn_qty

          - net -> net_qty (min - mrn)

          - jms -> jms_qty from telecom_indus_po

          - difference -> difference_qty (jms - net)

          - rate -> rate

          - amount -> amount (net * rate)

        """

        def _fmt_curr(val: float) -> str:

            s = f"{float(val or 0):.2f}"

            parts = s.split(".")

            int_part = parts[0]

            dec = "." + parts[1]

            if len(int_part) <= 3:

                return int_part + dec

            last3 = int_part[-3:]

            rest = int_part[:-3]

            res = []

            while len(rest) > 2:

                res.append(rest[-2:])

                rest = rest[:-2]

            if rest:

                res.append(rest)

            res.reverse()

            return ",".join(res) + "," + last3 + dec



        def _fmt_num(val: float) -> str:

            return f"{float(val or 0):.2f}"



        query = self.db.query(ProjectMaterial)

        if po_no and site_id:

            query = query.filter(or_(ProjectMaterial.po_no == str(po_no).strip(), ProjectMaterial.site_id == str(site_id).strip()))

        elif po_no:

            query = query.filter(ProjectMaterial.po_no == str(po_no).strip())

        elif site_id:

            query = query.filter(ProjectMaterial.site_id == str(site_id).strip())



        materials = query.order_by(ProjectMaterial.material_management_id.asc()).all()

        # Pre-fetch Master indus_site_details site_code -> site_name map
        master_site_name_by_code = {}
        _mdb = master_db
        _owns_mdb = False
        if _mdb is None:
            try:
                from app.db.session import SessionLocal
                _mdb = SessionLocal()
                _owns_mdb = True
            except Exception:
                _mdb = None
        if _mdb is not None:
            try:
                from sqlalchemy import text as _text
                for sc, sn in _mdb.execute(
                    _text("SELECT site_code, site_name FROM indus_site_details WHERE site_code IS NOT NULL AND site_name IS NOT NULL")
                ).fetchall():
                    ck = str(sc or "").strip().lower()
                    sv = str(sn or "").strip()
                    if ck and sv and sv.lower() != ck:
                        master_site_name_by_code[ck] = sv
            except Exception:
                pass
            finally:
                if _owns_mdb:
                    _mdb.close()

        # Pre-fetch telecom_project metadata by po_no / site_id (load_only avoids multi-MB BYTEA columns)
        from sqlalchemy.orm import load_only
        proj_by_po = {}
        proj_by_site = {}
        for p in self.db.query(TelecomProject).options(
            load_only(
                TelecomProject.project_id,
                TelecomProject.po_no,
                TelecomProject.site_id,
                TelecomProject.site_name,
                TelecomProject.project_code,
                TelecomProject.project_type,
                TelecomProject.sub_project_type,
                TelecomProject.po_type,
            )
        ).all():
            if p.po_no:
                proj_by_po[str(p.po_no).strip()] = p
            if p.site_id:
                proj_by_site[str(p.site_id).strip()] = p

        # Pre-fetch telecom_indus_po items across all POs present in materials
        po_items_by_po = {}
        po_items_global = {}
        po_nos_needed = list({str(m.po_no).strip() for m in materials if m.po_no and str(m.po_no).strip()})
        if po_no and str(po_no).strip() not in po_nos_needed:
            po_nos_needed.append(str(po_no).strip())
        if po_nos_needed:
            po_rows = self.db.query(TelecomIndusPo).filter(TelecomIndusPo.po_no.in_(po_nos_needed)).all()
            for r in po_rows:
                p_key = str(r.po_no or "").strip()
                bucket = po_items_by_po.setdefault(p_key, {})
                if r.item_description:
                    d_k = r.item_description.strip().lower()
                    bucket[d_k] = r
                    po_items_global.setdefault(d_k, r)
                if r.item_code:
                    c_k = r.item_code.strip().lower()
                    bucket[c_k] = r
                    po_items_global.setdefault(c_k, r)

        # Pre-fetch GBPA Item Name & GBPA Material Descriptions from Master DB
        gbpa_name_by_code = {}
        gbpa_name_by_desc = {}
        gbpa_desc_by_name = {}
        gbpa_code_by_name = {}
        gbpa_mats_by_code = {}
        gbpa_mats_by_name = {}
        _opened_master = False
        _mdb = master_db
        try:
            if _mdb is None:
                from app.db.session import SessionLocal
                _mdb = SessionLocal()
                _opened_master = True
            from app.models.indus_gbpa import IndusCustomerGbpa
            from app.models.indus_gbpa_material import IndusCustomerGbpaMaterial

            for g in _mdb.query(
                IndusCustomerGbpa.item_code,
                IndusCustomerGbpa.item_name,
                IndusCustomerGbpa.item_description,
            ).all():
                g_name = str(g.item_name or "").strip()
                g_code = str(g.item_code or "").strip()
                g_desc = str(g.item_description or "").strip()
                if g_name:
                    if g_code:
                        gbpa_name_by_code.setdefault(g_code.lower(), g_name)
                        gbpa_code_by_name.setdefault(g_name.lower(), g_code)
                    if g_desc:
                        gbpa_name_by_desc.setdefault(g_desc.lower(), g_name)
                        gbpa_desc_by_name.setdefault(g_name.lower(), g_desc)

            prod_uom_by_desc: Dict[str, str] = {}
            try:
                from app.models.product import CompanyProduct
                for cp_desc, cp_name, cp_uom in _mdb.query(
                    CompanyProduct.material_description,
                    CompanyProduct.product_name,
                    CompanyProduct.uom,
                ).all():
                    u_str = str(cp_uom or "").strip()
                    if not u_str:
                        continue
                    if cp_desc and str(cp_desc).strip():
                        prod_uom_by_desc.setdefault(str(cp_desc).strip().lower(), u_str)
                    if cp_name and str(cp_name).strip():
                        prod_uom_by_desc.setdefault(str(cp_name).strip().lower(), u_str)
            except Exception:
                pass

            def _is_numeric_str(val: str) -> bool:
                try:
                    float(str(val or "").strip())
                    return True
                except (ValueError, TypeError):
                    return False

            for gm in _mdb.query(
                IndusCustomerGbpaMaterial.item_code,
                IndusCustomerGbpaMaterial.item_name,
                IndusCustomerGbpaMaterial.material_code,
                IndusCustomerGbpaMaterial.material_description,
                IndusCustomerGbpaMaterial.material_type,
                IndusCustomerGbpaMaterial.uom,
            ).all():
                m_desc = str(gm.material_description or "").strip()
                if not m_desc:
                    continue
                raw_gm_uom = str(gm.uom or "").strip()
                if raw_gm_uom and _is_numeric_str(raw_gm_uom):
                    qty_per_unit = float(raw_gm_uom)
                    resolved_gm_uom = prod_uom_by_desc.get(m_desc.lower(), "")
                else:
                    qty_per_unit = 1.0
                    resolved_gm_uom = prod_uom_by_desc.get(m_desc.lower()) or raw_gm_uom
                entry = {
                    "materialCode": str(gm.material_code or "").strip(),
                    "materialDescription": m_desc,
                    "materialType": str(gm.material_type or "").strip(),
                    "uom": resolved_gm_uom,
                    "qtyPerUnit": qty_per_unit,
                }
                gm_code = str(gm.item_code or "").strip().lower()
                gm_name = str(gm.item_name or "").strip().lower()
                if gm_code:
                    gbpa_mats_by_code.setdefault(gm_code, []).append(entry)
                if gm_name:
                    gbpa_mats_by_name.setdefault(gm_name, []).append(entry)
        except Exception:
            pass
        finally:
            if _opened_master and _mdb is not None:
                try:
                    _mdb.close()
                except Exception:
                    pass

        results = []
        for mat in materials:
            pno_str = (mat.po_no or "").strip()
            proj = proj_by_po.get(pno_str) or proj_by_site.get((mat.site_id or "").strip())
            raw_mat_name = (mat.materials_name or "").strip()
            raw_mat_desc = (mat.materials_description or "").strip()
            desc_key = raw_mat_name.lower()

            po_bucket = po_items_by_po.get(pno_str) or po_items_global
            po_item = po_bucket.get(desc_key) or (po_bucket.get(raw_mat_desc.lower()) if raw_mat_desc else None)
            if not po_item and desc_key:
                for k, v in po_bucket.items():
                    if k and (k in desc_key or desc_key in k):
                        po_item = v
                        break

            # Resolve GBPA Item Name (never show raw PO description when GBPA item_name is mapped)
            po_code = str(po_item.item_code or "").strip() if po_item else ""
            po_desc = str(po_item.item_description or "").strip() if po_item else ""
            resolved_item_name = (
                (gbpa_name_by_code.get(po_code.lower()) if po_code else None)
                or gbpa_name_by_desc.get(desc_key)
                or gbpa_name_by_code.get(desc_key)
                or (gbpa_name_by_desc.get(raw_mat_desc.lower()) if raw_mat_desc else None)
                or (gbpa_name_by_desc.get(po_desc.lower()) if po_desc else None)
                or raw_mat_name
            )
            resolved_item_code = po_code or gbpa_code_by_name.get(resolved_item_name.lower(), "")

            # Resolve mapped GBPA Material Descriptions for this Item Name / Code
            gbpa_mats = (
                (gbpa_mats_by_code.get(resolved_item_code.lower()) if resolved_item_code else None)
                or gbpa_mats_by_name.get(resolved_item_name.lower())
                or []
            )
            # Deduplicate mapped child materials by materialDescription
            seen_gm = set()
            dedup_gbpa_mats = []
            for gm in gbpa_mats:
                dk = gm["materialDescription"].lower()
                if dk not in seen_gm:
                    seen_gm.add(dk)
                    dedup_gbpa_mats.append(gm)

            # Ensure Material Description is the actual material description, not the PO/GBPA description
            import re as _re_mat
            cleaned_raw_desc = _re_mat.sub(r"\s*(?:\((?:Parent|Child)\)|-\s*Child\s*(?:Name|Component))\s*$", "", raw_mat_desc, flags=_re_mat.IGNORECASE).strip()
            gbpa_po_desc = gbpa_desc_by_name.get(resolved_item_name.lower(), "")
            is_raw_desc_po_like = (
                not cleaned_raw_desc
                or (po_desc and cleaned_raw_desc.lower() == po_desc.lower())
                or (gbpa_po_desc and cleaned_raw_desc.lower() == gbpa_po_desc.lower())
                or (raw_mat_name and cleaned_raw_desc.lower() == raw_mat_name.lower())
                or (resolved_item_name and cleaned_raw_desc.lower() == resolved_item_name.lower())
            )
            if dedup_gbpa_mats and is_raw_desc_po_like:
                resolved_mat_desc = dedup_gbpa_mats[0]["materialDescription"]
            elif is_raw_desc_po_like:
                resolved_mat_desc = resolved_item_name
            else:
                resolved_mat_desc = cleaned_raw_desc or resolved_item_name

            req_qty = float(mat.request_qty or 0)
            disp_qty = float(mat.dispatched_qty or 0)
            mrn_qty = float(mat.mrn_qty or 0)
            net_qty = float(mat.net_qty if mat.net_qty is not None else (disp_qty - mrn_qty))
            
            jms_val = float(po_item.jms_qty if po_item and po_item.jms_qty is not None else (mat.jms_qty if getattr(mat, 'jms_qty', None) is not None else (float(mat.mrr_qty or 0) + disp_qty if mat.mrr_qty is not None else req_qty)))
            mrr_qty = float(mat.mrr_qty if mat.mrr_qty is not None else (jms_val - disp_qty))
            diff_qty = float(mat.difference_qty if mat.difference_qty is not None else (jms_val - net_qty))
            rate_val = float(mat.rate) if mat.rate is not None else 0.0
            amt_val = float(mat.amount) if (mat.amount is not None and rate_val > 0) else (net_qty * rate_val)
            req_date_obj = mat.request_date
            if not req_date_obj and getattr(mat, "created_at", None):
                req_date_obj = mat.created_at.date() if isinstance(mat.created_at, datetime) else mat.created_at
            req_date_str = req_date_obj.strftime("%d/%m/%Y") if req_date_obj else ""
            if req_date_obj:
                rd = req_date_obj.date() if isinstance(req_date_obj, datetime) else req_date_obj
                ageing_val = f"{max(0, (date.today() - rd).days)} Days"
            else:
                ageing_val = "0 Days"

            mat_sid_low = str(mat.site_id or (proj.site_id if proj else "") or "").strip().lower()
            raw_proj_sn = str(proj.site_name or "").strip() if proj else ""
            if raw_proj_sn and (not mat_sid_low or raw_proj_sn.lower() != mat_sid_low):
                resolved_site_name = raw_proj_sn
            else:
                resolved_site_name = master_site_name_by_code.get(mat_sid_low, "")

            results.append({
                "id": f"mat-{mat.material_management_id}",
                "materialManagementId": mat.material_management_id,
                "poNo": mat.po_no or "",
                "siteId": mat.site_id or "",
                "siteName": resolved_site_name,
                "projectId": (proj.project_code if proj and proj.project_code else ""),
                "projectType": (proj.project_type if proj and proj.project_type else ""),
                "subProjectType": (proj.sub_project_type if proj and proj.sub_project_type else ""),
                "requestBy": mat.request_by or "",
                "requestDate": req_date_str,
                "ageing": ageing_val,
                "materialType": mat.materials_type or "",
                "itemName": resolved_item_name,
                "materialName": resolved_item_name,
                "boqName": resolved_item_name,
                "itemCode": resolved_item_code,
                "materialsDescription": resolved_mat_desc,
                "poDescription": po_desc or gbpa_po_desc,
                "gbpaMaterials": dedup_gbpa_mats,
                "uom": (mat.uom or (po_item.uom if po_item else "Set")).upper(),
                "qty": _fmt_num(req_qty),
                "mir": _fmt_num(req_qty),
                "min": _fmt_num(disp_qty),
                "mrr": _fmt_num(mrr_qty),
                "mrn": _fmt_num(mrn_qty),
                "net": _fmt_num(net_qty),
                "jms": _fmt_num(jms_val),
                "difference": _fmt_num(diff_qty),
                "rate": _fmt_curr(rate_val),
                "amount": _fmt_curr(amt_val),
                "raw_mir": req_qty,
                "raw_min": disp_qty,
                "raw_mrr": mrr_qty,
                "raw_mrn": mrn_qty,
                "raw_net": net_qty,
                "raw_jms": jms_val,
                "raw_difference": diff_qty,
                "raw_rate": rate_val,
                "raw_amount": amt_val,
                "minStatus": getattr(mat, "min_status", None) or ""
            })

        return results



    def save_project_material(self, data: Dict[str, Any]) -> Dict[str, Any]:

        """

        Creates or updates a material row in `project_materials`.

        """

        mat_id = data.get("material_management_id") or data.get("materialManagementId")

        if not mat_id and data.get("id"):

            str_id = str(data["id"]).replace("mat-", "")

            if str_id.isdigit():

                mat_id = int(str_id)



        target_mat = None

        if mat_id:

            try:

                target_mat = self.db.query(ProjectMaterial).filter(ProjectMaterial.material_management_id == int(mat_id)).first()

            except Exception:

                target_mat = None



        mat_name = str(data.get("materials_name") or data.get("materialName") or data.get("boqName") or "").strip()
        mat_desc = str(data.get("materials_description") or data.get("materialDescription") or mat_name).strip()

        po_no = str(data.get("po_no") or "").strip()

        site_id = str(data.get("site_id") or "").strip()



        # Find line item in telecom_indus_po for jms_qty and rate

        po_item = None

        if po_no and mat_name:

            po_item = self.db.query(TelecomIndusPo).filter(

                TelecomIndusPo.po_no == po_no,

                or_(

                    TelecomIndusPo.item_description.ilike(f"%{mat_name}%"),

                    TelecomIndusPo.item_code.ilike(f"%{mat_name}%")

                )

            ).first()



        jms_val = float(po_item.jms_qty if po_item and po_item.jms_qty is not None else (data.get("jms_qty") or data.get("jms") or 0))

        rate_val = float(data.get("rate") or 0)

        disp_val = float(data.get("dispatched_qty") if data.get("dispatched_qty") is not None else (data.get("min") or 0))

        mrn_val = float(data.get("mrn_qty") if data.get("mrn_qty") is not None else (data.get("mrn") or 0))

        req_val = float(data.get("request_qty") if data.get("request_qty") is not None else (data.get("mir") or 0))



        net_val = disp_val - mrn_val

        mrr_val = jms_val - disp_val

        diff_val = jms_val - net_val

        amt_val = net_val * rate_val



        uom_val = (data.get("uom") or (po_item.uom if po_item else "Set")).upper()



        if not target_mat and po_no and mat_desc:
            q_match = self.db.query(ProjectMaterial).filter(
                ProjectMaterial.po_no == po_no,
                ProjectMaterial.materials_name == mat_name,
                ProjectMaterial.materials_description == mat_desc,
            )
            if site_id:
                q_match = q_match.filter(ProjectMaterial.site_id == site_id)
            target_mat = q_match.first()

        if target_mat:
            target_mat.materials_name = mat_name
            target_mat.materials_description = mat_desc
            target_mat.uom = uom_val
            target_mat.request_qty = req_val
            target_mat.dispatched_qty = disp_val
            target_mat.mrn_qty = mrn_val
            target_mat.net_qty = net_val
            target_mat.mrr_qty = mrr_val
            target_mat.jms_qty = jms_val
            target_mat.difference_qty = diff_val
            target_mat.rate = rate_val
            target_mat.amount = amt_val
        else:
            target_mat = ProjectMaterial(
                company_name=data.get("company_name", "Nexus"),
                customer_name=data.get("customer_name") or (po_item.customer_name if po_item else "Indus Towers Ltd"),
                po_no=po_no,
                site_id=site_id,
                materials_name=mat_name,
                materials_description=mat_desc,
                uom=uom_val,
                request_qty=req_val,
                dispatched_qty=disp_val,
                mrn_qty=mrn_val,
                net_qty=net_val,
                mrr_qty=mrr_val,

                jms_qty=jms_val,
                difference_qty=diff_val,
                rate=rate_val,

                amount=amt_val

            )

            self.db.add(target_mat)



        self.db.commit()

        self.db.refresh(target_mat)



        return {

            "id": f"mat-{target_mat.material_management_id}",

            "materialManagementId": target_mat.material_management_id,

            "materialName": target_mat.materials_name,

            "boqName": target_mat.materials_name,

            "uom": target_mat.uom,

            "mir": req_val,

            "min": disp_val,

            "mrr": mrr_val,

            "mrn": mrn_val,

            "net": net_val,

            "jms": jms_val,

            "difference": diff_val,

            "rate": rate_val,

            "amount": amt_val

        }

