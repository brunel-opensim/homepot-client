import { describe, it, expect } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import TabBar from '../components/TabBar'

function LocationProbe() {
  const location = useLocation()
  return <div>path:{location.pathname}</div>
}

describe('TabBar', () => {
  it('highlights the current tab and navigates between tabs', () => {
    render(
      <MemoryRouter initialEntries={['/logs']}>
        <TabBar />
        <LocationProbe />
      </MemoryRouter>,
    )

    expect(screen.getByRole('button', { name: 'Logs' })).toHaveClass('text-emerald-400')
    expect(screen.getByRole('button', { name: 'Home' })).toHaveClass('text-slate-500')

    fireEvent.click(screen.getByRole('button', { name: 'Home' }))
    expect(screen.getByText('path:/home')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Home' })).toHaveClass('text-emerald-400')
  })
})
