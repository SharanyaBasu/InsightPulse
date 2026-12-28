import { test, expect } from '@playwright/test';
const history = Array.from({ length: 80 }, (_, i) => ({ date: new Date(Date.UTC(2026, 0, i + 1)).toISOString().slice(0, 10), sp500: 5000 + i * 10, gold: 2000 - i * 2, tnx: 4 + i / 1000 }));
const overview = {
  market_cards: [{ symbol: 'sp500', name: 'S&P 500', price: 5790, change_1d: 0.3, change_1w: 1.5, change_1m: 4.2, sparkline: [1, 1.05, 1.02, 1.08], observed_on: '2026-03-21' }, { symbol: 'vgk', name: 'Europe', price: 85, change_1d: null }],
  sentiment: { label: 'Neutral', score: 0, equity_trend: 'Mixed', drivers: ['Equities up', 'Gold down'] },
  macro: {}, regions: [{ region: 'US', change_1m: 4.2 }], sectors: [{ sector: 'Technology', change_1m: 5 }],
};
async function mock(page) {
  await page.route('**/api/**', route => route.fulfill({ json: route.request().url().endsWith('/overview') ? overview : route.request().url().endsWith('/summary/daily') ? { headline: 'Equities rise as gold retreats', regime_summary: 'Mixed conditions across markets.', key_changes: ['Equities gained.'] } : history }));
}

for (const width of [1440, 768, 390, 320]) {
  test(`all pages fit a ${width}px viewport without runtime errors`, async ({ page }) => {
    await mock(page);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.setViewportSize({ width, height: 900 });
    for (const path of ['/', '/cross-asset', '/sectors', '/signals', '/scenario']) {
      await page.goto(path);
      await expect(page.locator('main h1')).toBeVisible();
      await expect.poll(() => page.locator('main').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    }
    expect(errors).toEqual([]);
  });
}

test('navigation uses links without global shortcuts or the help dialog', async ({ page }) => {
  await mock(page);
  await page.goto('/');
  await expect(page.getByRole('heading', {name:'What moved markets?'})).toBeVisible();
  const nav = page.getByRole('navigation');
  await expect(nav.getByRole('link')).toHaveCount(6);
  await expect(nav.getByRole('button')).toHaveCount(0);
  await page.keyboard.press('?');
  await page.keyboard.press('5');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page).toHaveURL(/\/$/);
  await nav.getByRole('link', {name:'SECTORS'}).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', {name:/Regional performance/})).toBeVisible();
});

test('overview consolidates signals and keeps detailed comparisons on their tabs', async ({ page }) => {
  await mock(page);
  const data = {...overview,
    market_cards: [...overview.market_cards, {symbol:'gold',name:'Gold',price:2000,observed_on:'2026-03-21',change_1d:-0.52}],
    sentiment:{label:'Risk-On',score:0.53,equity_trend:'Bullish',sp500_sma_50d:5621.32,drivers:['Equities z +1.21','Inverse VIX z -0.78']},
    regime:{regime:'Transitional / Unstable',confidence:'Low',description:'Volatility contained.',
      signals:{vix:{value:16.2,percentile:35.5,level:'Subdued'},dispersion:{value:3.52,level:'Low'}}},
    correlations:[{pair:'S&P 500 vs DXY', key:'spx_vs_dxy', correlation:0.41, label:'Positive'}]};
  await page.route('**/api/overview', route => route.fulfill({json:data}));
  await page.goto('/');
  const brief = page.getByRole('region', {name:'Daily brief'});
  await expect(brief.locator('.brief-headline')).toHaveText('Equities rise as gold retreats');
  for (const term of ['Risk-On', 'Score +0.53', 'Bullish', '5D +1.50%', '50D SMA 5621.32',
    'Transitional / Unstable', 'Low confidence', 'Volatility contained.', 'Equities z +1.21', 'Inverse VIX z -0.78',
    '16.20', 'percentile 35.5', '3.52%', '+0.41', 'Mixed conditions across markets.', 'Equities gained.']) {
    await expect(brief.getByText(term).first()).toBeVisible();
  }
  await expect(brief).not.toContainText(/Taking risk|Mixed signals|Rising/);
  await expect(page.getByRole('heading',{name:/Regional performance|Sector performance|Key correlations|Market pulse/})).toHaveCount(0);
  await page.getByRole('link', {name:'CROSS-ASSET'}).click();
  await expect(page.getByText('S&P 500 vs DXY', {exact:true})).toBeVisible();
});

test('history dialog opens from keyboard, reports failure, retries and restores focus', async ({ page }) => {
  await mock(page);
  let fail = true;
  await page.route('**/api/history', route => fail ? route.fulfill({ status: 500, json: {} }) : route.fulfill({ json: history }));
  await page.goto('/');
  const card = page.getByRole('button', { name: 'View S&P 500 history' });
  await card.focus();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('History unavailable', { exact: true })).toBeVisible();
  const close = dialog.getByRole('button', { name: /Close/ });
  const retry = dialog.getByRole('button', { name: 'Retry' });
  await expect(close).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(retry).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(close).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(retry).toBeFocused();
  fail = false;
  await dialog.getByRole('button', { name: 'Retry' }).click();
  await expect(dialog.getByText(/over displayed period/)).toBeVisible();
  await expect(dialog.getByRole('button', { name: '3M', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await dialog.getByRole('button', { name: '1M', exact: true }).click();
  await expect(dialog.getByText(/21 observations/)).toBeVisible();
  await page.keyboard.press('1');
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(card).toBeFocused();
  await page.getByRole('button', { name: 'View Europe history' }).click();
  await expect(page.getByRole('dialog').getByText('No history for this asset', { exact: true })).toBeVisible();
});

test('overview retry recovers and failed refresh preserves quotes', async ({ page }) => {
  await mock(page);
  let fail = true;
  await page.route('**/api/overview', route => fail ? route.fulfill({ status: 500, json: {} }) : route.fulfill({ json: overview }));
  await page.goto('/');
  await expect(page.getByText('Market snapshot unavailable', { exact: true })).toBeVisible();
  fail = false;
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(page.getByRole('button', { name: 'View S&P 500 history' })).toBeVisible();
  fail = true;
  await page.locator('main').focus();
  await page.getByRole('button', { name:'Check prices' }).click();
  await expect(page.getByText('Showing the previous market snapshot.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'View S&P 500 history' })).toBeVisible();
});

test('signals recovers from history failure, normalizes comparison, and protects select input', async ({ page }) => {
  await mock(page);
  let fail = true;
  await page.route('**/api/history', route => fail ? route.fulfill({ status: 500, json: {} }) : route.fulfill({ json: history }));
  await page.goto('/signals');
  await expect(page.getByText('History feed unavailable')).toBeVisible();
  fail = false;
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(page.getByText(/Each series starts at 0%/)).toBeVisible();
  await expect(page.getByText('Unavailable in this window: VIX.')).toBeVisible();
  await page.getByLabel('Asset', { exact: true }).focus();
  await page.keyboard.press('1');
  await expect(page).toHaveURL(/\/signals$/);
  await page.getByRole('button', { name: '1M', exact: true }).click();
  await expect(page.getByText(/21 observations/)).toBeVisible();
});

test('cross-asset empty pair keeps controls available to recover', async ({ page }) => {
  await mock(page);
  const sparse = history.map((row, i) => ({ ...row, gold: i === 0 ? 2000 : null }));
  await page.route('**/api/history', route => route.fulfill({ json: sparse }));
  await page.goto('/cross-asset');
  await expect(page.getByText('NO OVERLAPPING HISTORY')).toBeVisible();
  await page.getByLabel('Comparison asset').selectOption('tnx');
  await expect(page.getByRole('heading', { name: 'Normalized performance' })).toBeVisible();
});

test('dashboard to comparison journey updates the selected series and period', async ({ page }) => {
  await mock(page);
  await page.goto('/');
  await expect(page.getByText('Equities rise as gold retreats')).toBeVisible();
  await page.getByRole('navigation').getByRole('link', { name: /CROSS-ASSET/ }).click();
  await expect(page.getByRole('heading', { name: 'Normalized performance' })).toBeVisible();
  await expect(page.getByLabel('Comparison asset')).toHaveValue('gold');
  await page.getByLabel('Comparison asset').selectOption('tnx');
  await expect(page.getByLabel('Comparison asset')).toHaveValue('tnx');
  await expect(page.getByLabel('Series performance summary')).toContainText('10-Year Treasury');
  await expect(page.getByLabel('Series performance summary')).not.toContainText('Gold');
  await page.getByRole('button', { name: '1M', exact: true }).click();
  await expect(page.getByText(/21 observations/)).toBeVisible();
  await expect(page.getByLabel('Analysis window')).toContainText('21');
});

test('intraday prices load on request and stay separate from daily closes', async ({ page }) => {
  await mock(page);
  let requests = 0;
  await page.route('https://www.tradingview-widget.com/**', route => {
    requests++;
    return route.fulfill({contentType: 'text/html', body: '<div>quote stream</div>'});
  });
  await page.goto('/');
  const show = page.getByRole('button', { name: 'Intraday quotes' });
  await expect(show).toBeVisible();
  expect(requests).toBe(0);
  await show.click();
  await expect(page.frameLocator('.intraday-card iframe').getByText('quote stream')).toBeVisible();
  await expect(page.locator('iframe')).toHaveCount(1);
  await expect(page.locator('.market-card')).toHaveCount(0);
  await expect(page.locator('iframe[src*="ticker-tape"]')).toHaveCount(0);
  await page.getByRole('button', { name: 'Daily closes', exact: true }).click();
  await expect(page.locator('iframe')).toHaveCount(0);
});

test('quote cards label exact instruments and leave closing history unchanged', async ({ page }) => {
  const daily = {
    ...overview,
    cross_asset: [
      {symbol:'bitcoin', name:'Bitcoin', price:90000, observed_on:'2026-03-20'},
      {symbol:'vgk', name:'Fund', price:13, observed_on:'2026-03-20'},
      {symbol:'usd_index', name:'DXY', price:97},
    ],
  };
  await page.route('**/api/**', route => route.fulfill({json: route.request().url().endsWith('/overview') ? daily : []}));
  await page.route('https://www.tradingview-widget.com/**', route =>
    route.fulfill({contentType:'text/html', body:'<span>Embedded prices</span>'}));
  await page.goto('/');
  await page.getByText('Star assets to follow them here').click();
  await page.getByRole('button',{name:'☆ Bitcoin'}).click();
  await expect(page.locator('.intraday-card')).toHaveCount(0);
  await page.getByRole('button',{name:'Intraday quotes'}).click();
  await expect(page.locator('.intraday-card')).toHaveCount(2);
  const crypto = page.getByRole('article',{name:'Bitcoin intraday'});
  await expect(crypto).toContainText('Streaming');
  await expect(crypto).toContainText('90,000.00');
  await expect(crypto.locator('iframe')).toHaveAttribute('src', /BITSTAMP%3ABTCUSD/);
  const fund = page.getByRole('article',{name:'Europe intraday'});
  await expect(fund).toContainText('Delayed');
  await expect(fund.locator('iframe')).toHaveAttribute('src', /AMEX%3AVGK/);
  await page.setViewportSize({width:320,height:800});
  await expect.poll(() => page.locator('main').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await page.getByRole('link',{name:'Jump to Bitcoin intraday quote'}).click();
  await expect(crypto).toBeFocused();
  await crypto.getByRole('button').click();
  await expect(page.getByRole('dialog')).toContainText('Bitcoin · History');
  await page.keyboard.press('Escape');
  await page.getByRole('button',{name:'Daily closes',exact:true}).click();
  await expect(page.locator('iframe')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'View S&P 500 history'})).toBeVisible();
  await expect(page.getByRole('button',{name:'View Europe history'})).toBeVisible();
});
