'use strict';

const GrabFoodHistory = (() => {
  const cash = value => Number.isFinite(value) ? 'S$' + value.toLocaleString('en-SG', {minimumFractionDigits:2, maximumFractionDigits:2}) : 'Unavailable';
  const date = iso => new Date(iso + 'T12:00:00+08:00').toLocaleDateString('en-SG',
    {day:'numeric', month:'short', year:'numeric', timeZone:'Asia/Singapore'});
  const month = key => new Date(key + '-01T12:00:00+08:00').toLocaleDateString('en-SG',
    {month:'long', year:'numeric', timeZone:'Asia/Singapore'});

  function node(tag, text) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function orderRow(order) {
    const detail = node('details');
    const title = order.merchant || order.venue || 'Statement order';
    detail.append(node('summary', date(order.date) + ' · ' + order.time + ' · ' + title + ' · ' + cash(order.paid)));
    if (!order.items) {
      detail.append(node('p','The statement records the total paid. Item and fee details are unavailable.'));
      return detail;
    }
    const list = node('ul');
    for (const item of order.items) {
      const line = node('li', item.quantity + ' × ' + item.name + ' · ' + cash(item.line_total));
      if (item.choices?.length) line.append(node('small', item.choices.join(' · ')));
      list.append(line);
    }
    detail.append(list, node('p', 'Food subtotal · ' + cash(order.subtotal)));
    for (const fee of order.adjustments) {
      detail.append(node('p', fee.label + ' · ' + (fee.amount < 0 ? '−' : '') + cash(Math.abs(fee.amount))));
    }
    detail.append(node('strong', 'Total paid · ' + cash(order.paid)));
    return detail;
  }

  function addPrivateOrders(root, food) {
    const label = node('label', 'Open private order file');
    const input = node('input');
    input.type = 'file'; input.accept = '.json,application/json'; label.append(input);
    const status = node('p'); status.setAttribute('role', 'status');
    const orders = node('div');
    const clear = node('button', 'Close private orders'); clear.type = 'button'; clear.hidden = true;
    let generation = 0;
    function reset() {
      generation++; orders.replaceChildren(); status.textContent = ''; clear.hidden = true;
    }
    clear.addEventListener('click', () => { reset(); input.value = ''; input.focus(); });
    input.addEventListener('change', async () => {
      reset();
      const ticket = generation, file = input.files[0];
      if (!file) return;
      try {
        const data = JSON.parse(await file.text());
        if (ticket !== generation) return;
        if (data.format !== 'grabfood-orders-v1' || data.currency !== 'SGD' || !Array.isArray(data.orders)) throw Error();
        const fragment = document.createDocumentFragment();
        let cents = 0;
        for (const row of data.orders) {
          if (!Number.isFinite(row.paid) || row.paid < 0 || !/^\d{4}-\d\d-\d\d$/.test(row.date) ||
              !/^\d\d:\d\d$/.test(row.time)) throw Error();
          cents += Math.round(row.paid * 100);
          fragment.append(orderRow(row));
        }
        orders.append(fragment); clear.hidden = false;
        const matches = data.orders.length === food.order_count && cents === Math.round(food.total_spend_sgd * 100);
        status.textContent = data.orders.length + ' private orders · ' + cash(cents/100) +
          (matches ? '. Count and spend match this dashboard.' : '. This file covers a different snapshot.');
      } catch {
        reset(); input.value = ''; status.textContent = 'Choose the GrabFood orders JSON from your private history export.';
      }
    });
    root.append(node('h3','Individual orders'), node('p','Choose your private GrabFood orders JSON to explore merchants, items and fees. The file stays in this tab and clears when you close it.'), label, status, clear, orders);
  }

  function render(root, data) {
    const food = data.food || {}, count = food.order_count || 0;
    root.replaceChildren();
    const stats = node('div'); stats.className = 'food-statistics';
    for (const [value, label] of [[count, 'Orders'], [cash(food.total_spend_sgd),'Paid in SGD'],
      [cash(data.summary?.average_food_order),'Average order']]) {
      const cell = node('div'); cell.append(node('strong',value), node('span',label)); stats.append(cell);
    }
    root.append(stats);
    if (food.email_orders) {
      const e = food.email_orders;
      root.append(node('p', e.count + ' orders verified by email receipt · ' + cash(e.total_spend) +
        ' · ' + date(e.start) + ' to ' + date(e.end) + '. Included in the totals above.'));
    }
    const periods = (data.monthly || []).filter(m => Number.isFinite(m.GrabFood) && m.component_counts?.GrabFood >= 5).reverse();
    root.append(node('h3','Monthly food spending'));
    if (periods.length) {
      const table=node('table'), head=table.createTHead().insertRow(), body=table.createTBody();
      for (const label of ['Month', 'Orders', 'Paid', 'Average']) {
        const th=node('th',label); th.scope='col'; head.append(th);
      }
      for (const m of periods) {
        const row=body.insertRow(), n=m.component_counts.GrabFood;
        for (const value of [month(m.month), n, cash(m.GrabFood), cash(m.GrabFood/n)]) row.insertCell().textContent=value;
      }
      root.append(table);
    }
    root.append(node('small','Monthly amounts appear for months with at least five recorded food orders.'));
    const venues = food.top_restaurants || [];
    if (venues.length) {
      root.append(node('h3','Frequently recorded order locations'));
      for (const v of venues) root.append(node('p', v.restaurant + ' · ' + v.count + ' orders · ' + cash(v.total_spend)));
    }
    addPrivateOrders(root, food);
  }
  return {render};
})();
