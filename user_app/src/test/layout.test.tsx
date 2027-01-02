import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import AppFrame, { CenterScreen } from '../components/AppFrame'

describe('bounded app layout', () => {
  it('declares a device-width viewport that supports Android edge-to-edge safe areas', () => {
    const html = fs.readFileSync(path.resolve(process.cwd(), 'index.html'), 'utf-8')
    expect(html).toContain('width=device-width')
    expect(html).toContain('initial-scale=1.0')
    expect(html).toContain('viewport-fit=cover')
  })

  it('bounds the app frame by viewport and preferred phone dimensions', () => {
    const { container } = render(
      <MemoryRouter initialEntries={['/home']}>
        <AppFrame subtitle="Test" icon="home">
          <div>Content</div>
        </AppFrame>
      </MemoryRouter>,
    )

    expect(container.querySelector('.app-viewport')).toBeInTheDocument()
    expect(container.querySelector('.max-w-sm')).toHaveClass(
      'h-full',
      'max-h-[var(--app-frame-max-height)]',
    )
    expect(container.firstElementChild?.firstElementChild).toHaveClass('max-w-sm')
  })

  it('uses the scrollable bounded shell for centred status screens', () => {
    const { container } = render(<CenterScreen>Status</CenterScreen>)
    expect(container.querySelector('.app-scroll-viewport')).toBeInTheDocument()
    expect(container.querySelector('.max-w-sm')).toBeInTheDocument()
  })
})
