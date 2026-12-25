-- OTIF: share of shipped work orders that finished on or before the promised day.
-- In this practice ERP every order ships in full, so OTIF equals the on-time share.
-- Sample: shipped work orders on plant 'live'. Reproduce: python -m ctb.kpis
select
  count(*) as shipped_orders,
  sum(case when actual_end_day <= expected_delivery_day then 1 else 0 end) as on_time_orders,
  round(100.0 * sum(case when actual_end_day <= expected_delivery_day then 1 else 0 end) / count(*), 1) as otif_pct,
  round(avg(case when actual_end_day > expected_delivery_day then actual_end_day - expected_delivery_day end), 2) as avg_days_late_when_late
from work_order
where plant = 'live'
  and actual_end_day is not null;
