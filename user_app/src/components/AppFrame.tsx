import type { ReactNode } from 'react'
import Icon, { type IconName } from './Icon'
import TabBar from './TabBar'

/** Centered card used for loading and terminal status screens. */
export function CenterScreen({
  cardClassName = '',
  children,
}: {
  cardClassName?: string
  children: ReactNode
}) {
  return (
    <div className="app-scroll-viewport bg-slate-900 flex items-center justify-center font-sans">
      <div
        className={`w-full max-w-sm bg-slate-800 rounded-2xl shadow-2xl border border-slate-700 p-8 ${cardClassName}`}
      >
        {children}
      </div>
    </div>
  )
}

/**
 * Shared phone-sized app frame with the HOMEPOT header and bottom tab bar.
 * Views supply their scrollable content; Home passes a custom header action.
 */
export default function AppFrame({
  subtitle,
  icon,
  headerRight,
  children,
}: {
  subtitle: string
  icon: IconName
  headerRight?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="app-viewport bg-slate-900 flex items-center justify-center font-sans">
      <div className="w-full max-w-sm h-full max-h-[var(--app-frame-max-height)] bg-slate-800 rounded-2xl shadow-2xl border border-slate-700 flex flex-col overflow-hidden">
        <div className="flex items-center justify-between px-5 pt-5 pb-3 border-b border-slate-700 shrink-0">
          <div>
            <h1 className="text-slate-100 font-bold text-base tracking-wide">HOMEPOT Agent</h1>
            <p className="text-slate-500 text-xs">{subtitle}</p>
          </div>
          {headerRight ?? (
            <div className="w-8 h-8 rounded-full bg-slate-700 border border-slate-600 flex items-center justify-center">
              <span className="text-base">
                <Icon name={icon} />
              </span>
            </div>
          )}
        </div>
        {children}
        <TabBar />
      </div>
    </div>
  )
}
