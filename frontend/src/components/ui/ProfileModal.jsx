import React from 'react';
import { User, Mail, AtSign, Shield, CheckCircle } from 'lucide-react';
import { Dialog, DialogContent, DialogTitle } from './dialog';

const PROFILE_THEMES = {
  admin: {
    main: 'indigo',
    gradient: 'from-indigo-600 via-purple-600 to-indigo-800',
    bg: 'bg-indigo-500/10',
    border: 'border-indigo-500/20',
    text: 'text-indigo-300',
    shadow: 'shadow-indigo-500/20',
  },
  viewer: {
    main: 'slate',
    gradient: 'from-slate-600 via-slate-700 to-slate-900',
    bg: 'bg-slate-500/10',
    border: 'border-slate-500/20',
    text: 'text-slate-300',
    shadow: 'shadow-slate-500/20',
  },
  default: {
    main: 'teal',
    gradient: 'from-teal-600 via-emerald-600 to-teal-800',
    bg: 'bg-teal-500/10',
    border: 'border-teal-500/20',
    text: 'text-teal-300',
    shadow: 'shadow-teal-500/20',
  },
};

function resolveProfileRole(user) {
  const isAdmin = user.isAdmin || user.role === 'Admin';
  const isViewer = user.role === 'Viewer';
  const themeKey = isAdmin ? 'admin' : isViewer ? 'viewer' : 'default';
  return {
    isAdmin,
    isViewer,
    theme: PROFILE_THEMES[themeKey],
    roleLabel: isAdmin ? 'Admin' : isViewer ? 'Viewer' : user.role || 'Technician',
  };
}

function ProfileBanner({ user, theme }) {
  return (
    <div className={`h-24 bg-gradient-to-r ${theme.gradient} relative`}>
      {/* Decorative patterns */}
      <div className="absolute inset-0 opacity-20 bg-[url('https://www.transparenttextures.com/patterns/cubes.png')] mix-blend-overlay"></div>
      <div className="absolute top-3 left-3 text-white/50 text-[10px] font-mono border border-white/10 px-1.5 py-0.5 rounded bg-black/10 backdrop-blur-sm">
        ID: {user?.username || user?.email || '\u2014'}
      </div>
    </div>
  );
}

function ProfileAvatarRow({ user, theme, isAdmin, isViewer }) {
  const initial = user.fullName?.[0]?.toUpperCase() || user.username?.[0]?.toUpperCase() || 'U';
  return (
    <div className="flex justify-between items-end -mt-10 mb-4">
      <div className={`w-20 h-20 rounded-full p-1 bg-slate-950 shadow-xl ${theme.shadow}`}>
        <div
          className={`w-full h-full rounded-full bg-gradient-to-br ${theme.gradient} flex items-center justify-center text-2xl font-bold text-white shadow-inner`}
        >
          {initial}
        </div>
      </div>

      <div
        className={`px-3 py-1 rounded-full text-[10px] font-bold tracking-wider border bg-slate-900/80 backdrop-blur ${theme.text} ${theme.border} flex items-center gap-1.5 mb-2 shadow-lg`}
      >
        <div className={`w-1.5 h-1.5 rounded-full bg-${theme.main}-400 animate-pulse`}></div>
        {isAdmin ? 'ADMIN' : isViewer ? 'VIEWER' : 'ACTIVE'}
      </div>
    </div>
  );
}

function ProfileIdentity({ user, theme }) {
  return (
    <div className="space-y-0.5 mb-5">
      <h2 className="text-xl font-bold text-white tracking-tight leading-tight">
        {user.fullName || user.username}
      </h2>
      <p className="text-slate-400 text-sm flex items-center gap-2">
        <span className={`inline-block w-3 h-[1px] bg-${theme.main}-500`}></span>
        {user.email}
      </p>
    </div>
  );
}

function ProfileVerificationCard({ theme }) {
  return (
    <div
      className={`mb-4 p-3 rounded-xl border ${theme.border} ${theme.bg} relative overflow-hidden group`}
    >
      <div className="absolute top-0 right-0 p-2 opacity-10 group-hover:opacity-20 transition-opacity">
        <Shield className="w-12 h-12" />
      </div>
      <div className="flex items-center gap-3">
        <div className={`p-1.5 rounded-lg bg-slate-900/50 ${theme.text}`}>
          <CheckCircle className="w-4 h-4" />
        </div>
        <div>
          <h3 className={`text-xs font-bold ${theme.text}`}>Account Verified</h3>
          <p className="text-[10px] text-slate-400">Security checks passed.</p>
        </div>
      </div>
    </div>
  );
}

const PROFILE_FIELDS = [
  { Icon: User, label: 'Full Name', key: 'fullName' },
  { Icon: AtSign, label: 'Username', key: 'username' },
  { Icon: Mail, label: 'Email', key: 'email' },
  { Icon: Shield, label: 'Role Authorization', key: 'role' },
];

function ProfileFieldRow({ Icon, label, value, theme }) {
  return (
    <div className="group flex items-center gap-3 p-2.5 rounded-lg bg-slate-900/50 border border-slate-800 hover:border-slate-700 hover:bg-slate-900 transition-all duration-200">
      <div
        className={`flex-shrink-0 w-8 h-8 rounded-md bg-slate-950 border border-slate-800 flex items-center justify-center text-slate-400 group-hover:${theme.text} group-hover:border-${theme.main}-500/30 transition-colors`}
      >
        {React.createElement(Icon, { className: 'w-4 h-4' })}
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-[9px] uppercase font-bold text-slate-500 tracking-wider mb-0.5">
          {label}
        </p>
        <p className="text-xs font-medium text-slate-200 truncate">{value}</p>
      </div>
    </div>
  );
}

function ProfileDetailsGrid({ user, roleLabel, theme }) {
  return (
    <div className="grid grid-cols-1 gap-2">
      {PROFILE_FIELDS.map(({ Icon, label, key }) => (
        <ProfileFieldRow
          key={key}
          Icon={Icon}
          label={label}
          value={key === 'role' ? roleLabel : user[key] || 'Not set'}
          theme={theme}
        />
      ))}
    </div>
  );
}

function ProfileContent({ user }) {
  const { isAdmin, isViewer, theme, roleLabel } = resolveProfileRole(user);
  return (
    <>
      <ProfileBanner user={user} theme={theme} />

      <div className="px-5 pb-6 relative">
        <ProfileAvatarRow user={user} theme={theme} isAdmin={isAdmin} isViewer={isViewer} />
        <ProfileIdentity user={user} theme={theme} />
        <ProfileVerificationCard theme={theme} />
        <ProfileDetailsGrid user={user} roleLabel={roleLabel} theme={theme} />
        <div className="mt-6 flex items-center justify-center text-[10px] text-slate-600 pt-3 border-t border-slate-900">
          <span>HOMEPOT Client v{import.meta.env.VITE_APP_VERSION || 'dev'}</span>
        </div>
      </div>
    </>
  );
}

export default function ProfileModal({ open, onOpenChange, user }) {
  if (!user) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="p-0 bg-slate-950 border-slate-800 text-white w-full max-w-sm overflow-hidden rounded-3xl shadow-2xl">
        <DialogTitle className="sr-only">User Profile</DialogTitle>
        <ProfileContent user={user} />
      </DialogContent>
    </Dialog>
  );
}
