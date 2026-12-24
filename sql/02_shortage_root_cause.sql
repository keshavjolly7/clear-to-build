-- Shortage root cause: open work orders that have not started, exploded through the BOM.
-- Stock is allocated in due-date order, so a later order cannot claim parts an earlier one already needs.
-- The blocking part is the uncovered line with the largest gap.
-- Sample: open unstarted work orders on plant 'live'. Reproduce: python -m ctb.kpis
with needed as (
  select
    w.name as work_order,
    w.production_item,
    w.expected_delivery_day,
    b.item_code,
    i.item_name,
    w.qty * b.qty as qty_needed,
    coalesce(n.actual_qty, 0) as on_hand
  from work_order w
  join bom_item b on b.parent = w.production_item
  join item i on i.item_code = b.item_code
  left join bin n on n.plant = w.plant and n.item_code = b.item_code
  where w.plant = 'live'
    and w.actual_end_day is null
    and w.actual_start_day is null
),
allocated as (
  select *,
    sum(qty_needed) over (partition by item_code order by expected_delivery_day, work_order) as cum_needed
  from needed
),
short as (
  select *,
    max(0, cum_needed - on_hand) as uncovered
  from allocated
)
select
  work_order,
  production_item,
  expected_delivery_day,
  item_code as blocking_part,
  item_name as blocking_part_name,
  qty_needed,
  on_hand,
  cum_needed,
  uncovered
from short
where uncovered > 0
order by expected_delivery_day, work_order, uncovered desc, item_code;
