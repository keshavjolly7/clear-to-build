-- ABC-XYZ for component parts.
-- ABC: share of usage value (BOM quantity x work-order quantity x standard rate).
--   A = first 80% of value, B = next 15%, C = the rest.
-- XYZ: coefficient of variation of weekly demand. X < 0.5, Y < 1.0, else Z.
-- Weeks with no demand are left out, so this is a demo classification, not a planning standard.
-- Sample: all work orders on plant 'live'. Reproduce: python -m ctb.kpis
with usage as (
  select
    b.item_code,
    i.item_name,
    sum(w.qty * b.qty) as qty_used,
    sum(w.qty * b.qty * i.standard_rate) as usage_value
  from work_order w
  join bom_item b on b.parent = w.production_item
  join item i on i.item_code = b.item_code
  where w.plant = 'live'
    and i.is_product = 0
  group by b.item_code, i.item_name
),
ranked as (
  select *,
    sum(usage_value) over (order by usage_value desc, item_code) as running_value,
    sum(usage_value) over () as total_value
  from usage
),
weekly as (
  select
    b.item_code,
    (w.creation_day / 5) as week,
    sum(w.qty * b.qty) as week_qty
  from work_order w
  join bom_item b on b.parent = w.production_item
  where w.plant = 'live'
  group by b.item_code, week
),
xyz as (
  select
    item_code,
    count(*) as weeks_with_demand,
    avg(week_qty) as mean_week_qty,
    avg(week_qty * week_qty) - avg(week_qty) * avg(week_qty) as var_week_qty
  from weekly
  group by item_code
)
select
  r.item_code,
  r.item_name,
  round(r.qty_used, 2) as qty_used,
  round(r.usage_value, 2) as usage_value,
  round(100.0 * r.running_value / r.total_value, 1) as cumulative_value_pct,
  case
    when r.running_value / r.total_value <= 0.80 then 'A'
    when r.running_value / r.total_value <= 0.95 then 'B'
    else 'C'
  end as abc,
  x.weeks_with_demand,
  round(x.mean_week_qty, 2) as mean_week_qty,
  round(case when x.mean_week_qty = 0 then null else sqrt(max(x.var_week_qty, 0)) / x.mean_week_qty end, 3) as demand_cv,
  case
    when x.mean_week_qty = 0 then 'Z'
    when sqrt(max(x.var_week_qty, 0)) / x.mean_week_qty < 0.5 then 'X'
    when sqrt(max(x.var_week_qty, 0)) / x.mean_week_qty < 1.0 then 'Y'
    else 'Z'
  end as xyz
from ranked r
join xyz x on x.item_code = r.item_code
order by r.usage_value desc, r.item_code;
