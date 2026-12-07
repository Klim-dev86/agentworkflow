import { expect, test } from '@playwright/test'

test('application fits within the viewport', async ({ page }, testInfo) => {
  await page.goto('/')

  const expectedViewport =
    testInfo.project.name === 'desktop' ? { width: 1280, height: 720 } : { width: 320, height: 640 }

  expect(page.viewportSize()).toEqual(expectedViewport)

  const card = page.getByRole('region', {
    name: 'Task Manager',
    exact: true,
  })

  await expect(card).toBeVisible()

  await expect(
    card.getByRole('heading', {
      level: 1,
      name: 'Task Manager',
    }),
  ).toBeVisible()

  await page.evaluate(async () => {
    await document.fonts.ready
  })

  const layout = await page.evaluate(() => ({
    viewportWidth: window.innerWidth,
    documentWidth: document.documentElement.scrollWidth,
    bodyWidth: document.body.scrollWidth,
  }))

  expect(layout.viewportWidth).toBe(expectedViewport.width)
  expect(layout.documentWidth).toBeLessThanOrEqual(layout.viewportWidth)
  expect(layout.bodyWidth).toBeLessThanOrEqual(layout.viewportWidth)

  const box = await card.boundingBox()

  if (!box) {
    throw new Error('Application card has no bounding box')
  }

  expect(box.width).toBeGreaterThan(0)
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(layout.viewportWidth)

  console.log('Viewport:', expectedViewport)
  console.log('Document layout:', layout)
  console.log('Card bounds:', box)
  console.log('PASS: No horizontal overflow')

  if (process.env.AW_VISUAL_REVIEW === '1') {
    const path = testInfo.outputPath(`visual-${testInfo.project.name}.png`)

    await page.screenshot({
      path,
      animations: 'disabled',
      scale: 'css',
    })

    await testInfo.attach('visual-review', {
      path,
      contentType: 'image/png',
    })

    console.log('Visual artifact:', path)
  }
})
