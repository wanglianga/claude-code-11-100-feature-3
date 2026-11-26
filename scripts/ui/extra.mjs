import { chromium } from 'playwright'
import { mkdirSync } from 'node:fs'
const B = process.env.APP_BASE || 'http://127.0.0.1:8000'
const OUT = process.env.OUT_DIR || 'ui-shots'
const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] })
const ctx = await browser.newContext({ viewport: { width: 1500, height: 1000 } })
const page = await ctx.newPage()
const errs = []
page.on('pageerror', e => errs.push('PAGEERROR ' + e.message))
page.on('console', m => { if (m.type() === 'error') errs.push('CONSOLE ' + m.text()) })
const shot = async (n) => {
  mkdirSync(OUT, { recursive: true })
  await page.screenshot({ path: `${OUT}/${n}.png`, fullPage: true })
}
async function login(u, p) {
  await page.goto(B + '/login', { waitUntil: 'networkidle' })
  await page.evaluate(() => localStorage.clear())
  await page.goto(B + '/login', { waitUntil: 'networkidle' })
  await page.fill('input[type=text]', u); await page.fill('input[type=password]', p)
  await page.click('button[type=submit]'); await page.waitForLoadState('networkidle'); await page.waitForTimeout(400)
}
// planner: approve remnant plan and create ticket -> for second picker conflict demo
await login('planner', 'planner123')
await page.goto(B + '/requirements/1', { waitUntil: 'networkidle' })
await page.waitForTimeout(500)
const opt = page.locator('button:has-text("选择此方案")')
if (await opt.count()) { await opt.first().click(); await page.waitForTimeout(400) }
const appr = page.locator('button:has-text("批准此方案")')
if (await appr.count()) { await appr.first().click(); await page.waitForTimeout(700) }
const mk = page.locator('button:has-text("生成领料单")')
if (await mk.count()) { await mk.first().click(); await page.waitForTimeout(700) }
await shot('x1-two-tickets')
// handover view
await page.goto(B + '/handover', { waitUntil: 'networkidle' })
await page.waitForTimeout(700)
await shot('x2-handover')
// sign the two cut pieces, then check progress shows missing 1500x2
const n = await page.locator('select').count()
if (n) {
  await page.click('button:has-text("提交项目签收")')
  await page.waitForTimeout(900)
  await shot('x3-handover-signed')
}
// picker2 tries to pick shared bar
await login('picker2', 'picker123')
await page.goto(B + '/picking', { waitUntil: 'networkidle' })
await page.waitForTimeout(600)
const pending = page.locator('.demo-user', { hasText: '待扫码确认' }).first()
await pending.click()
await page.waitForTimeout(500)
for (let i = 0; i < 3; i++) { const b = page.locator('button:has-text("模拟扫")').first(); if (!(await b.count())) break; await b.click(); await page.waitForTimeout(300) }
await page.locator('button:has-text("确认领料并锁定原材")').click()
await page.waitForTimeout(1200)
await shot('x4-conflict')
console.log('ERRS', JSON.stringify(errs, null, 1))
await browser.close()
