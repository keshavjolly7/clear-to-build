-- Open purchase-order aging against the plant day stored in plant_state.
-- Age is working days since the order was placed. Past-promise means the promised day has gone by.
-- Only promised and confirmed dates are used.
-- Sample: open purchase orders on plant 'live'. Reproduce: python -m ctb.kpis
select
  p.name as purchase_order,
  p.supplier,
  p.item_code,
  p.qty,
  p.transaction_day as placed_day,
  p.schedule_day as promised_day,
  p.confirmed_day,
  p.order_type,
  cast(json_extract(s.body, '$.day') as integer) as plant_day,
  cast(json_extract(s.body, '$.day') as integer) - p.transaction_day as age_working_days,
  p.schedule_day - cast(json_extract(s.body, '$.day') as integer) as days_to_promise,
  case
    when p.schedule_day < cast(json_extract(s.body, '$.day') as integer) then 'past promise'
    when p.schedule_day - cast(json_extract(s.body, '$.day') as integer) <= 5 then 'due this week'
    else 'open'
  end as aging_bucket
from purchase_order p
join plant_state s on s.plant = p.plant
where p.plant = 'live'
  and p.status = 'To Receive'
order by age_working_days desc, p.name;
