import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { credentialStorage } from '../services/credentialStorage';
import { claimDevice } from '../services/api';
import { apiBaseUrl } from '../config/api';

function darwinToMacOS(darwinMajor: number): string {
  if (darwinMajor >= 20) return `macOS ${darwinMajor - 9}`
  if (darwinMajor === 19) return 'macOS 10.15'
  if (darwinMajor === 18) return 'macOS 10.14'
  if (darwinMajor === 17) return 'macOS 10.13'
  if (darwinMajor === 16) return 'macOS 10.12'
  if (darwinMajor === 15) return 'macOS 10.11'
  if (darwinMajor === 14) return 'macOS 10.10'
  if (darwinMajor === 13) return 'macOS 10.9'
  if (darwinMajor === 12) return 'macOS 10.8'
  if (darwinMajor === 11) return 'macOS 10.7'
  if (darwinMajor === 10) return 'macOS 10.6'
  return darwinMajor > 0 ? `macOS 10.${darwinMajor - 4}` : 'macOS'
}

function nativeOSDetails(platform: string, release: string): string {
  const p = platform.toLowerCase()
  const r = release || ''
  if (p.includes('win')) {
    const winMatch = r.match(/^(\d+)\.(\d+)\.?(\d*)/)
    if (winMatch) {
      const major = parseInt(winMatch[1], 10)
      const minor = parseInt(winMatch[2], 10)
      const build = winMatch[3] ? parseInt(winMatch[3], 10) : 0
      if (major === 10 && minor === 0) {
        if (build >= 22000) return 'Windows 11'
        if (build > 0) return 'Windows 10'
        return 'Windows 10'
      }
      if (major === 6 && minor === 3) return 'Windows 8.1'
      if (major === 6 && minor === 2) return 'Windows 8'
      if (major === 6 && minor === 1) return 'Windows 7'
      if (major === 6 && minor === 0) return 'Windows Vista'
      if (major === 5) return 'Windows XP'
    }
    return 'Windows'
  }
  if (p.includes('darwin') || p.includes('mac')) {
    const major = parseInt(r.split('.')[0] || '0', 10)
    return darwinToMacOS(major)
  }
  if (p.includes('linux')) {
    return r ? `Linux ${r.split('-')[0]}` : 'Linux'
  }
  if (p.includes('android')) return r ? `Android ${r}` : 'Android'
  return platform ? platform.charAt(0).toUpperCase() + platform.slice(1) : 'Unknown'
}

export default function ClaimDevice() {
  const navigate = useNavigate();
  const { setDeviceInfo, setIsProvisioned } = useApp();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [form, setForm] = useState({
    intentId: '',
    claimToken: '',
    deviceName: '',
    deviceType: 'pos_terminal',
    deviceOs: '',
  });

  useEffect(() => {
    let cancelled = false
    async function detect() {
      try {
        const dna = await window.electronAPI?.device?.dna?.()
        if (cancelled || !dna?.platform) return
        const detected = nativeOSDetails(dna.platform, dna.release || '')
        if (detected && !cancelled) {
          setForm((prev) => (prev.deviceOs ? prev : { ...prev, deviceOs: detected }))
        }
      } catch {
        // Fall back to manual selection.
      }
    }
    void detect()
    return () => { cancelled = true }
  }, []);

  const deviceTypes = [
    'pos_terminal',
    'virtual_terminal',
    'kiosk',
    'tablet',
    'mobile_scanner',
    'printer',
    'scanner',
    'signage',
  ];

  const osOptions = [
    'Android',
    'iOS',
    'Windows 11',
    'Windows 10',
    'Windows 8.1',
    'Windows 8',
    'Windows 7',
    'Windows',
    'macOS 15',
    'macOS 14',
    'macOS 13',
    'macOS',
    'Linux',
    'Other',
  ];

  const handleChange = (field: string, value: string) => {
    setForm((prev) => ({ ...prev, [field]: value }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError('');

    try {
      const deviceOs = form.deviceOs || navigator.platform || 'Unknown';
      const deviceName = form.deviceName || `Device-${Math.random().toString(36).slice(2, 8)}`;

      const result = await claimDevice({
        intent_id: form.intentId,
        claim_token: form.claimToken,
        device_name: deviceName,
        device_type: form.deviceType,
        os_details: deviceOs,
      });

      await credentialStorage.save({
        deviceId: result.device_id,
        apiKey: result.api_key,
        siteId: result.site_id,
        deviceName,
        deviceType: form.deviceType,
        deviceOs,
        enrollmentMethod: 'pre-provisioned',
        backendUrl: apiBaseUrl.replace('/api/v1', ''),
      });

      const agentResult = await window.electronAPI?.agent.start();
      if (agentResult && !agentResult.started) {
        throw new Error('Device claimed, but the local agent could not start. Restart the app to connect.');
      }

      setDeviceInfo({
        deviceId: result.device_id,
        siteId: result.site_id,
        deviceName,
        token: result.api_key,
      });
      setIsProvisioned(true);
      navigate('/home');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Claim failed');
    } finally {
      setLoading(false);
    }
  };

  const handleBackToSetup = () => {
    navigate('/setup');
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-gray-900 to-gray-800 text-white flex flex-col">
      <div className="flex-1 p-6 flex flex-col justify-center max-w-md mx-auto w-full">
        <div className="text-center mb-8">
          <div className="text-5xl mb-3">🔗</div>
          <h1 className="text-2xl font-bold">Claim Device</h1>
          <p className="text-gray-400 mt-2">
            Enter the claim token provided by your administrator
          </p>
        </div>

        {error && (
          <div className="mb-4 p-3 bg-red-900/50 border border-red-700 rounded-lg text-sm text-red-200">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-sm font-medium text-gray-300 mb-1">
              Intent ID *
            </label>
            <input
              type="text"
              value={form.intentId}
              onChange={(e) => handleChange('intentId', e.target.value)}
              placeholder="Intent ID from administrator"
              required
              disabled={loading}
              className="w-full px-4 py-3 bg-gray-700 border border-gray-600 rounded-lg text-white placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-300 mb-1">
              Claim Token *
            </label>
            <input
              type="text"
              value={form.claimToken}
              onChange={(e) => handleChange('claimToken', e.target.value)}
              placeholder="Claim token from administrator"
              required
              disabled={loading}
              className="w-full px-4 py-3 bg-gray-700 border border-gray-600 rounded-lg text-white placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>

          <div>
            <label className="block text-sm font-medium text-gray-300 mb-1">
              Device Name
            </label>
            <input
              type="text"
              value={form.deviceName}
              onChange={(e) => handleChange('deviceName', e.target.value)}
              placeholder="e.g. Kitchen POS A"
              disabled={loading}
              className="w-full px-4 py-3 bg-gray-700 border border-gray-600 rounded-lg text-white placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>

          <div>
            <label className="block text-sm font-medium text-gray-300 mb-1">
              Device Type *
            </label>
            <select
              value={form.deviceType}
              onChange={(e) => handleChange('deviceType', e.target.value)}
              required
              disabled={loading}
              className="w-full px-4 py-3 bg-gray-700 border border-gray-600 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              {deviceTypes.map((dt) => (
                <option key={dt} value={dt}>
                  {dt.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-sm font-medium text-gray-300 mb-1">
              Operating System
            </label>
            <select
              value={form.deviceOs}
              onChange={(e) => handleChange('deviceOs', e.target.value)}
              disabled={loading}
              className="w-full px-4 py-3 bg-gray-700 border border-gray-600 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              <option value="">Auto-detect</option>
              {osOptions.map((os) => (
                <option key={os} value={os}>
                  {os}
                </option>
              ))}
              {form.deviceOs && !osOptions.includes(form.deviceOs) && (
                <option value={form.deviceOs}>{form.deviceOs}</option>
              )}
            </select>
          </div>

          <button
            type="submit"
            disabled={loading || !form.intentId || !form.claimToken}
            className="w-full py-3 bg-blue-600 hover:bg-blue-700 disabled:bg-gray-600 disabled:cursor-not-allowed rounded-lg font-semibold transition-colors"
          >
            {loading ? 'Claiming...' : 'Claim Device'}
          </button>
        </form>

        <div className="mt-6 text-center">
          <button
            onClick={handleBackToSetup}
            disabled={loading}
            className="text-gray-400 hover:text-white text-sm underline disabled:opacity-50"
          >
            Back to setup options
          </button>
        </div>
      </div>
    </div>
  );
}
