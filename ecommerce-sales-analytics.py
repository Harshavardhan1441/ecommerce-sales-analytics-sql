"""E-commerce sales analytics (Python, SQL, Streamlit) in one file.

Install:  pip install streamlit pandas
Data:     put the Olist CSV files in a "data" folder next to this file
Run:      streamlit run ecommerce_sales_dashboard.py
"""
import sqlite3
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

BASE = Path(__file__).parent
DB = BASE / "shop.db"

# ---------- 1. Load the data ----------
# table: (file, columns we need) - fewer columns keeps shop.db small enough for GitHub
FILES = {
    "orders": ("olist_orders_dataset.csv",
               ["order_id", "customer_id", "order_status", "order_purchase_timestamp"]),
    "order_items": ("olist_order_items_dataset.csv", ["order_id", "product_id", "price"]),
    "products": ("olist_products_dataset.csv", ["product_id", "product_category_name"]),
    "customers": ("olist_customers_dataset.csv",
                  ["customer_id", "customer_unique_id", "customer_state"]),
    "categories": ("product_category_name_translation.csv",
                   ["product_category_name", "product_category_name_english"]),
}

SETUP = """
CREATE INDEX idx_orders ON orders(order_id);
CREATE INDEX idx_items ON order_items(order_id);
CREATE INDEX idx_products ON products(product_id);
CREATE INDEX idx_customers ON customers(customer_id);

DROP VIEW IF EXISTS sales;
CREATE VIEW sales AS
SELECT o.order_id,
       c.customer_unique_id AS customer,
       c.customer_state     AS state,
       DATE(o.order_purchase_timestamp) AS order_date,
       i.product_id,
       COALESCE(t.product_category_name_english, 'unknown') AS category,
       i.price
FROM orders o
JOIN order_items i ON i.order_id = o.order_id
JOIN customers c   ON c.customer_id = o.customer_id
LEFT JOIN products p   ON p.product_id = i.product_id
LEFT JOIN categories t ON t.product_category_name = p.product_category_name
WHERE o.order_status = 'delivered';
"""


def build_database():
    """Load the CSV files into a temporary database, then rename it to shop.db."""
    tmp = BASE / "shop.tmp"
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    try:
        for table, (filename, columns) in FILES.items():
            df = pd.read_csv(BASE / "data" / filename, usecols=columns, encoding="utf-8-sig")
            df.to_sql(table, conn, index=False)
        conn.executescript(SETUP)
        conn.commit()
    finally:
        conn.close()
    tmp.replace(DB)


# ---------- 2. SQL queries ----------
WHERE = "WHERE order_date BETWEEN :start AND :end AND (:state = 'All' OR state = :state)"

KPIS = f"""
SELECT COALESCE(SUM(price), 0) AS revenue,
       COUNT(DISTINCT order_id) AS orders,
       COALESCE(SUM(price) / COUNT(DISTINCT order_id), 0) AS avg_order_value
FROM sales {WHERE};
"""

MONTHLY = f"""
WITH monthly AS (
    SELECT strftime('%Y-%m', order_date) AS month, SUM(price) AS revenue
    FROM sales {WHERE}
    GROUP BY month
)
SELECT month,
       ROUND(revenue, 2) AS revenue,
       ROUND(100.0 * (revenue - LAG(revenue) OVER (ORDER BY month))
             / LAG(revenue) OVER (ORDER BY month), 1) AS growth_pct
FROM monthly
ORDER BY month;
"""

CATEGORIES = f"""
SELECT category, ROUND(SUM(price), 2) AS revenue
FROM sales {WHERE}
GROUP BY category
ORDER BY revenue DESC
LIMIT 10;
"""

STATES = f"""
SELECT state, ROUND(SUM(price), 2) AS revenue
FROM sales {WHERE}
GROUP BY state
ORDER BY revenue DESC;
"""

REPEAT = f"""
WITH per_customer AS (
    SELECT customer, COUNT(DISTINCT order_id) AS n
    FROM sales {WHERE}
    GROUP BY customer
)
SELECT COALESCE(100.0 * SUM(n > 1) / COUNT(*), 0) AS repeat_pct
FROM per_customer;
"""

TOP_PRODUCTS = f"""
WITH totals AS (
    SELECT category, product_id, SUM(price) AS revenue
    FROM sales {WHERE}
    GROUP BY category, product_id
),
ranked AS (
    SELECT *, RANK() OVER (PARTITION BY category ORDER BY revenue DESC) AS position
    FROM totals
)
SELECT category, position, product_id, ROUND(revenue, 2) AS revenue
FROM ranked
WHERE position <= 3
ORDER BY category, position;
"""

# ---------- 3. Dashboard ----------
st.set_page_config(page_title="E-commerce sales", layout="wide")
st.title("E-commerce sales")

if not DB.exists():
    try:
        with st.spinner("Loading the data (first run only)..."):
            build_database()
    except FileNotFoundError as e:
        st.error(f"Missing file: {e.filename}. Put the Olist CSV files in the data folder.")
        st.stop()


@st.cache_data
def run(sql, params=None):
    conn = sqlite3.connect(DB)
    try:
        return pd.read_sql(sql, conn, params=params)
    finally:
        conn.close()


bounds = run("SELECT MIN(order_date) AS lo, MAX(order_date) AS hi FROM sales").iloc[0]
lo, hi = date.fromisoformat(bounds.lo), date.fromisoformat(bounds.hi)

# 2016 has very few orders, so start from 2017 when the data allows it
default_start = max(lo, date(2017, 1, 1)) if hi >= date(2017, 1, 1) else lo
dates = st.sidebar.date_input("Order dates", (default_start, hi), min_value=lo, max_value=hi)
states = run("SELECT DISTINCT state FROM sales ORDER BY state")["state"].tolist()
state = st.sidebar.selectbox("Customer state", ["All"] + states)

if len(dates) != 2:
    st.info("Pick an end date.")
    st.stop()

params = {"start": str(dates[0]), "end": str(dates[1]), "state": state}
kpi = run(KPIS, params).iloc[0]

if kpi.orders == 0:
    st.info("No delivered orders match these filters. Try a wider date range.")
    st.stop()

a, b, c, d = st.columns(4)
a.metric("Revenue (R$)", f"{kpi.revenue:,.0f}")
b.metric("Orders", f"{int(kpi.orders):,}")
c.metric("Average order value (R$)", f"{kpi.avg_order_value:,.2f}")
d.metric("Repeat customers", f"{run(REPEAT, params).iloc[0, 0]:.1f}%")

monthly = run(MONTHLY, params)
st.subheader("Monthly revenue")
st.line_chart(monthly, x="month", y="revenue")

left, right = st.columns(2)
with left:
    st.subheader("Top 10 categories")
    st.bar_chart(run(CATEGORIES, params), x="category", y="revenue", horizontal=True)
with right:
    st.subheader("Revenue by state")
    st.bar_chart(run(STATES, params), x="state", y="revenue")

st.subheader("Month-over-month growth")
st.dataframe(monthly, hide_index=True)

st.subheader("Top 3 products in each category")
products = run(TOP_PRODUCTS, params)
st.dataframe(products, hide_index=True)
st.download_button("Download CSV", products.to_csv(index=False), "top_products.csv")