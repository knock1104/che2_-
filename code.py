# -*- coding: utf-8 -*-
import streamlit as st
import sqlite3, uuid, re, datetime as dt
from contextlib import closing

DB_PATH = "bazaar.db"

# -------------------------
# 계정/권한 (사전 발급)
# -------------------------
USERS = {
    "rec1": {"password": "1234", "role": "recorder", "display": "기록자1"},
    "rec2": {"password": "1234", "role": "recorder", "display": "기록자2"},
    "admin": {"password": "1234", "role": "admin", "display": "관리자"},
}

# -------------------------
# DB 초기화
# -------------------------
def init_db():
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c = conn.cursor()
        c.execute("""
        CREATE TABLE IF NOT EXISTS exchanges (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            phone_digits TEXT NOT NULL,
            amount INTEGER NOT NULL,
            invite_used INTEGER NOT NULL DEFAULT 0,
            discount INTEGER NOT NULL DEFAULT 0,
            net_amount INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS refunds (
            id TEXT PRIMARY KEY,
            exchange_id TEXT NOT NULL,
            used_amount INTEGER NOT NULL,
            refund_amount INTEGER NOT NULL,
            invite_used INTEGER NOT NULL, -- 환불 시점에 재확인/표시용
            created_at TEXT NOT NULL,
            processed_by TEXT NOT NULL,
            FOREIGN KEY(exchange_id) REFERENCES exchanges(id)
        )
        """)
        conn.commit()

def digits_only(s: str) -> str:
    return re.sub(r"[^0-9]", "", s or "")

def now_iso():
    return dt.datetime.now().isoformat(timespec="seconds")

# -------------------------
# 세션 상태
# -------------------------
def init_session():
    if "auth" not in st.session_state:
        st.session_state.auth = {"signed_in": False, "user_id": None, "role": None, "display": None}
    if "nav" not in st.session_state:
        st.session_state.nav = "로그인"

# -------------------------
# 인증
# -------------------------
def login_form():
    st.title("🔐 로그인")
    st.caption("미리 발급된 계정으로만 접근합니다.")

    with st.form("login_form", clear_on_submit=False):
        user = st.text_input("아이디", placeholder="예: rec1 / admin")
        pw = st.text_input("비밀번호", type="password")
        submitted = st.form_submit_button("로그인")

    if submitted:
        u = USERS.get(user)
        if u and u["password"] == pw:
            st.session_state.auth = {"signed_in": True, "user_id": user, "role": u["role"], "display": u["display"]}
            st.success(f"환영합니다, {u['display']}님!")
            st.session_state.nav = "쿠폰교환 등록"
            st.rerun()
        else:
            st.error("아이디 또는 비밀번호가 올바르지 않습니다.")

def require_login():
    if not st.session_state.auth["signed_in"]:
        st.warning("로그인이 필요합니다.")
        st.session_state.nav = "로그인"
        st.stop()

def is_admin():
    return st.session_state.auth["role"] == "admin"

# -------------------------
# DB 액세스 도우미
# -------------------------
def insert_exchange(name, phone, amount, invite_used, created_by):
    phone_digits = digits_only(phone)
    discount = 1000 if invite_used else 0
    net_amount = max(amount - discount, 0)
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c = conn.cursor()
        ex_id = str(uuid.uuid4())
        c.execute("""
        INSERT INTO exchanges (id, name, phone, phone_digits, amount, invite_used, discount, net_amount, created_at, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (ex_id, name.strip(), phone.strip(), phone_digits, int(amount), int(invite_used), discount, net_amount, now_iso(), created_by))
        conn.commit()
    return ex_id, net_amount, discount

def search_exchanges(query_text):
    q = query_text.strip()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c = conn.cursor()
        if q == "":
            c.execute("SELECT * FROM exchanges ORDER BY created_at DESC LIMIT 50")
        else:
            qd = digits_only(q)
            if qd:
                # 전화번호 숫자검색 우선
                c.execute("""
                    SELECT * FROM exchanges
                    WHERE phone_digits = ?
                    ORDER BY created_at DESC
                """, (qd,))
            else:
                # 이름 LIKE 검색
                c.execute("""
                    SELECT * FROM exchanges
                    WHERE name LIKE ?
                    ORDER BY created_at DESC
                """, (f"%{q}%",))
        rows = c.fetchall()
    cols = [d[0] for d in c.description] if 'c' in locals() else []
    return cols, rows

def get_exchange_by_id(ex_id):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM exchanges WHERE id = ?", (ex_id,))
        row = c.fetchone()
    return row

def get_refunds_for_exchange(ex_id):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM refunds WHERE exchange_id = ? ORDER BY created_at", (ex_id,))
        rows = c.fetchall()
    return rows

def add_refund(exchange_id, used_amount, refund_amount, invite_used_flag, processed_by):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c = conn.cursor()
        # 합계 검증: 기존 net_amount, 환불누계 계산
        c.execute("SELECT net_amount FROM exchanges WHERE id = ?", (exchange_id,))
        ex = c.fetchone()
        if not ex:
            return False, "해당 교환건을 찾을 수 없습니다."
        net_amount = int(ex[0])

        c.execute("SELECT COALESCE(SUM(refund_amount),0) FROM refunds WHERE exchange_id = ?", (exchange_id,))
        refunded_total = int(c.fetchone()[0])

        remaining = net_amount - refunded_total
        if refund_amount > remaining:
            return False, f"잔액({remaining:,}원)를 초과하는 환불입니다."

        rid = str(uuid.uuid4())
        c.execute("""
            INSERT INTO refunds (id, exchange_id, used_amount, refund_amount, invite_used, created_at, processed_by)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (rid, exchange_id, int(used_amount), int(refund_amount), int(invite_used_flag), now_iso(), processed_by))
        conn.commit()
    return True, "환불이 등록되었습니다."

def get_kpis():
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c = conn.cursor()
        c.execute("SELECT COALESCE(SUM(net_amount),0), COUNT(*) FROM exchanges")
        total_net, ex_cnt = c.fetchone()
        c.execute("SELECT COALESCE(SUM(refund_amount),0), COUNT(*) FROM refunds")
        total_refund, rf_cnt = c.fetchone()
    total_remain = (total_net or 0) - (total_refund or 0)
    return {
        "총 교환(할인반영 후)": total_net or 0,
        "총 환불": total_refund or 0,
        "잔액(순수입)": total_remain,
        "교환 건수": ex_cnt or 0,
        "환불 건수": rf_cnt or 0
    }

# -------------------------
# 페이지들
# -------------------------
def page_login():
    login_form()

def page_exchange():
    require_login()
    st.title("🎫 쿠폰교환 등록")
    admin_mode = is_admin()
    if admin_mode:
        st.info("관리자 모드: 이 페이지는 열람 전용입니다. (입력/수정 불가)")

    with st.form("exchange_form", clear_on_submit=True):
        col1, col2 = st.columns(2)
        with col1:
            name = st.text_input("이름", disabled=admin_mode)
            phone = st.text_input("연락처(숫자/하이픈 허용)", placeholder="010-1234-5678", disabled=admin_mode)
        with col2:
            amount = st.number_input("금액(원)", min_value=0, step=1000, value=0, disabled=admin_mode)
            invite_used = st.checkbox("초대장 사용 (1,000원 할인)", value=False, disabled=admin_mode)

        submitted = st.form_submit_button("등록", disabled=admin_mode)

    if submitted:
        if not name.strip() or not phone.strip():
            st.error("이름과 연락처를 입력하세요.")
        else:
            ex_id, net_amt, dc = insert_exchange(
                name=name,
                phone=phone,
                amount=amount,
                invite_used=invite_used,
                created_by=st.session_state.auth["user_id"]
            )
            st.success(f"등록 완료! (할인: {dc:,}원, 최종 반영: {net_amt:,}원)")
            with st.expander("등록 상세 보기"):
                st.json({
                    "exchange_id": ex_id,
                    "name": name,
                    "phone": phone,
                    "amount": amount,
                    "discount": dc,
                    "net_amount": net_amt,
                    "invite_used": invite_used
                })

    st.divider()
    st.subheader("최근 등록 내역")
    cols, rows = search_exchanges("")
    if rows:
        st.dataframe([{cols[i]: r[i] for i in range(len(cols))} for r in rows], use_container_width=True, hide_index=True)
    else:
        st.caption("아직 등록된 교환건이 없습니다.")

def page_refund():
    require_login()
    st.title("↩️ 환불 등록")
    admin_mode = is_admin()
    if admin_mode:
        st.info("관리자 모드: 이 페이지는 열람 전용입니다. (입력/수정 불가)")

    st.markdown("#### 1) 교환건 검색")
    q = st.text_input("이름 또는 전화번호로 검색", placeholder="예: 김철수 또는 01012345678")
    cols, rows = search_exchanges(q)

    if not rows:
        st.caption("검색 결과가 없습니다.")
        return

    options = {f"{r[1]} / {r[2]} / {r[8]} (ID:{r[0][:8]}...)": r for r in rows}  # name / phone / created_at
    sel = st.selectbox("대상 교환건 선택", options=list(options.keys()), index=0)
    ex = options[sel]  # tuple row
    # exchanges 컬럼 순서:
    # 0:id,1:name,2:phone,3:phone_digits,4:amount,5:invite_used,6:discount,7:net_amount,8:created_at,9:created_by
    ex_id, name, phone, _, amount, invite_used, discount, net_amount, created_at, created_by = ex

    with st.expander("선택된 교환건 상세"):
        st.json({
            "exchange_id": ex_id,
            "name": name, "phone": phone,
            "original_amount": amount, "discount": discount, "net_amount": net_amount,
            "invite_used": bool(invite_used),
            "created_at": created_at, "created_by": created_by
        })

    # 환불 내역
    refunds = get_refunds_for_exchange(ex_id)
    refunded_total = sum(r[3] for r in refunds) if refunds else 0
    remain = net_amount - refunded_total

    st.markdown("#### 2) 환불 입력")
    st.write(f"- 현재 잔액(환불 가능 한도): **{remain:,}원**  / (총 반영금액 {net_amount:,}원 - 환불누계 {refunded_total:,}원)")
    with st.form("refund_form", clear_on_submit=True):
        used_amount = st.number_input("사용금액(원)", min_value=0, step=500, value=0, disabled=admin_mode)
        refund_amount = st.number_input("환불금액(원)", min_value=0, step=500, value=0, disabled=admin_mode)
        invite_used_now = st.checkbox("초대장 사용 여부(확인용 표기)", value=bool(invite_used), disabled=admin_mode)
        submitted = st.form_submit_button("환불 등록", disabled=admin_mode)

    if submitted:
        ok, msg = add_refund(
            exchange_id=ex_id,
            used_amount=used_amount,
            refund_amount=refund_amount,
            invite_used_flag=invite_used_now,
            processed_by=st.session_state.auth["user_id"]
        )
        if ok:
            st.success(msg)
            st.rerun()
        else:
            st.error(msg)

    st.markdown("#### 3) 환불 이력")
    refunds = get_refunds_for_exchange(ex_id)
    if refunds:
        # refunds: id, exchange_id, used_amount, refund_amount, invite_used, created_at, processed_by
        st.dataframe(
            [{
                "created_at": r[5],
                "used_amount": r[2],
                "refund_amount": r[3],
                "invite_used": bool(r[4]),
                "processed_by": r[6],
                "refund_id": r[0]
            } for r in refunds],
            use_container_width=True, hide_index=True
        )
    else:
        st.caption("환불 이력이 없습니다.")

def page_admin():
    require_login()
    st.title("🛡 관리자 페이지 (읽기 전용)")
    if not is_admin():
        st.warning("관리자 전용 페이지입니다.")
        st.stop()

    st.subheader("요약 KPI")
    kpis = get_kpis()
    c1, c2, c3 = st.columns(3)
    c1.metric("총 교환(할인반영 후)", f"{kpis['총 교환(할인반영 후)']:,} 원")
    c2.metric("총 환불", f"{kpis['총 환불']:,} 원")
    c3.metric("잔액(순수입)", f"{kpis['잔액(순수입)']:,} 원")
    st.caption(f"교환 건수: {kpis['교환 건수']:,} / 환불 건수: {kpis['환불 건수']:,}")

    st.divider()
    st.subheader("전체 교환 목록")
    cols, rows = search_exchanges("")
    if rows:
        st.dataframe([{cols[i]: r[i] for i in range(len(cols))} for r in rows], use_container_width=True, hide_index=True)
    else:
        st.caption("교환 데이터가 없습니다.")

    st.divider()
    st.subheader("환불 내역 (최근 순)")
    with closing(sqlite3.connect(DB_PATH)) as conn:
        c = conn.cursor()
        c.execute("""
        SELECT r.created_at, e.name, e.phone, r.used_amount, r.refund_amount, r.invite_used, r.processed_by, r.id
        FROM refunds r
        JOIN exchanges e ON e.id = r.exchange_id
        ORDER BY r.created_at DESC
        """)
        rows = c.fetchall()
    if rows:
        st.dataframe([
            {
                "created_at": row[0],
                "name": row[1],
                "phone": row[2],
                "used_amount": row[3],
                "refund_amount": row[4],
                "invite_used": bool(row[5]),
                "processed_by": row[6],
                "refund_id": row[7]
            } for row in rows
        ], use_container_width=True, hide_index=True)
    else:
        st.caption("환불 데이터가 없습니다.")

# -------------------------
# 앱 구동
# -------------------------
def sidebar_nav():
    role = st.session_state.auth["role"]
    signed = st.session_state.auth["signed_in"]
    st.sidebar.title("바자회 쿠폰 시스템")
    if signed:
        st.sidebar.success(f"{st.session_state.auth['display']} ({role})")
        st.sidebar.markdown("---")
        # 관리자도 모든 페이지 접근 가능(읽기 전용)
        choice = st.sidebar.radio(
            "페이지 이동",
            ["로그인", "쿠폰교환 등록", "환불등록", "관리자용"],
            index=["로그인", "쿠폰교환 등록", "환불등록", "관리자용"].index(st.session_state.nav),
            key="nav_radio"
        )
        st.session_state.nav = choice
        if st.sidebar.button("로그아웃"):
            st.session_state.auth = {"signed_in": False, "user_id": None, "role": None, "display": None}
            st.session_state.nav = "로그인"
            st.rerun()
    else:
        st.sidebar.info("로그인 해주세요.")
        st.session_state.nav = "로그인"

def main():
    st.set_page_config(page_title="바자회 쿠폰 시스템", page_icon="🎟", layout="wide")
    init_db()
    init_session()
    sidebar_nav()

    nav = st.session_state.nav
    if nav == "로그인":
        page_login()
    elif nav == "쿠폰교환 등록":
        page_exchange()
    elif nav == "환불등록":
        page_refund()
    elif nav == "관리자용":
        page_admin()
    else:
        page_login()

if __name__ == "__main__":
    main()
