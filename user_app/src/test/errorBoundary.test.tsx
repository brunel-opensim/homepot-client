import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import ErrorBoundary from '../components/ErrorBoundary'

function Bomb({ explode }: { explode: boolean }) {
  if (explode) throw new Error('Boom')
  return <div>Recovered content</div>
}

describe('ErrorBoundary', () => {
  it('renders the default fallback and retries after a child throws', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const view = render(
      <ErrorBoundary>
        <Bomb explode />
      </ErrorBoundary>,
    )

    expect(screen.getByText('Something went wrong')).toBeInTheDocument()
    expect(screen.getByText('Boom')).toBeInTheDocument()
    expect(errorSpy).toHaveBeenCalledWith('[ErrorBoundary]', expect.any(Error), expect.any(String))

    view.rerender(
      <ErrorBoundary>
        <Bomb explode={false} />
      </ErrorBoundary>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Try Again' }))
    expect(screen.getByText('Recovered content')).toBeInTheDocument()
    errorSpy.mockRestore()
  })

  it('supports a custom fallback and a generic message for empty errors', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    function EmptyError(): never {
      throw new Error('')
    }

    const { rerender } = render(
      <ErrorBoundary>
        <EmptyError />
      </ErrorBoundary>,
    )
    expect(screen.getByText('An unexpected error occurred')).toBeInTheDocument()

    rerender(
      <ErrorBoundary fallback={<div>Custom fallback</div>}>
        <Bomb explode />
      </ErrorBoundary>,
    )
    expect(screen.getByText('Custom fallback')).toBeInTheDocument()
    errorSpy.mockRestore()
  })
})
