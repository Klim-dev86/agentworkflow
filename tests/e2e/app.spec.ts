import { expect, test } from '@playwright/test'

test.describe('Task Manager application shell', () => {
  test('loads the application with an accessible heading', async ({ page }) => {
    const response = await page.goto('/')

    expect(response?.status()).toBe(200)

    await expect(page).toHaveTitle('Task Manager')

    const main = page.getByRole('main')

    await expect(main).toBeVisible()

    await expect(
      main.getByRole('heading', {
        level: 1,
        name: 'Task Manager',
        exact: true,
      }),
    ).toBeVisible()
  })

  test('displays the engineering baseline status', async ({ page }) => {
    await page.goto('/')

    await expect(
      page.getByRole('main').getByText('Engineering baseline ready.', {
        exact: true,
      }),
    ).toBeVisible()
  })
})
