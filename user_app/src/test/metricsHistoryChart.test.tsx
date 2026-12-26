import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import MetricsHistoryChart from '../components/MetricsHistoryChart'

describe('MetricsHistoryChart', () => {
  it('shows a no-data placeholder when every sample is missing', () => {
    render(<MetricsHistoryChart label="CPU" color="#22d3ee" values={[null, null]} />)

    expect(screen.getByText('no data')).toBeInTheDocument()
    expect(screen.getByText('CPU')).toBeInTheDocument()
    expect(document.querySelector('svg')).toBeNull()
  })

  it('renders a single-sample polyline and current percentage', () => {
    const { container } = render(
      <MetricsHistoryChart label="Memory" color="#34d399" values={[50]} />,
    )

    const line = container.querySelector('polyline')
    expect(line).toBeTruthy()
    expect(line?.getAttribute('points')).toBe('3.0,3.0')
    expect(line?.getAttribute('stroke')).toBe('#34d399')
    expect(screen.getByText('50%')).toBeInTheDocument()
    expect(screen.getByText(/Memory/)).toBeInTheDocument()
  })

  it('filters missing samples and maps the remaining series across the chart', () => {
    const { container } = render(
      <MetricsHistoryChart label="Disk" color="#f59e0b" values={[10, null, 90, null]} />,
    )

    const line = container.querySelector('polyline')
    expect(line?.getAttribute('points')).toBe('3.0,33.2 87.0,3.0')
    expect(screen.getByText('90%')).toBeInTheDocument()
  })
})
