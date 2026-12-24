-- On-hand stock against demand from open work orders, plus quantity still on order.
-- Cover is (on hand + open PO qty) / open demand. Below 1 means the open book is already short.
-- Sample: component parts on plant 'live'. Reproduce: python -m ctb.kpis
with demand as (
  select b.item_code, sum(w.qty * b.qty) as open_demand
  from work_order w
  join bom_item b on b.parent = w.production_item
  where w.plant = 'live'
    and w.actual_end_day is null
  group by b.item_code
),
inbound as (
  select item_code, sum(qty) as open_po_qty
  from purchase_order
  where plant = 'live'
    and status = 'To Receive'
  group by item_code
)
select
  i.item_code,
  i.item_name,
  i.default_supplier as supplier,
  coalesce(n.actual_qty, 0) as on_hand,
  coalesce(d.open_demand, 0) as open_demand,
  coalesce(p.open_po_qty, 0) as open_po_qty,
  coalesce(n.actual_qty, 0) + coalesce(p.open_po_qty, 0) - coalesce(d.open_demand, 0) as projected_balance,
  case
    when coalesce(d.open_demand, 0) = 0 then null
    else round((coalesce(n.actual_qty, 0) + coalesce(p.open_po_qty, 0)) / d.open_demand, 2)
  end as cover_ratio
from item i
left join bin n on n.item_code = i.item_code and n.plant = 'live'
left join demand d on d.item_code = i.item_code
left join inbound p on p.item_code = i.item_code
where i.is_product = 0
order by projected_balance, i.item_code;
