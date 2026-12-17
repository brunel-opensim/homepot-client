import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { credentialStorage } from '../services/credentialStorage';
import { claimDevice, fetchDeviceCatalog, type DeviceCatalog } from '../services/api';
import { backendBaseUrl } from '../config/api';
import { browserOSDetails, nativeOSDetails, osFamilyFromDetails } from '../utils/deviceIdentity';
import { rolesForFamily, roleToLegacyType } from '../utils/deviceTaxonomy';

export default function ClaimDevice() {
  const navigate = useNavigate();
  const { setDeviceInfo, setIsProvisioned } = useApp();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [catalog, setCatalog] = useState<DeviceCatalog | null>(null);
  const [form, setForm] = useState({
    intentId: '',
    claimToken: '',
    deviceName: '',
    deviceType: '',
    deviceOs: '',
  });

  useEffect(() => {
    let cancelled = false
    async function detect() {
      let detected = ''
      try {
        const dna = await window.electronAPI?.device?.dna?.()
        if (dna?.platform) {
          detected = nativeOSDetails(dna.platform, dna.release || '')
        }
      } catch {
        // Fall back to browser detection if the native bridge is unavailable.
      }
      if (!detected) detected = browserOSDetails()
      if (!cancelled && detected && detected !== 'web') {
        setForm((prev) => (prev.deviceOs ? prev : { ...prev, deviceOs: detected }))
      }
    }
    void detect()
    return () => { cancelled = true }
  }, []);

  useEffect(() => {
    let cancelled = false
    fetchDeviceCatalog()
      .then((data) => {
        if (!cancelled) setCatalog(data)
      })
      .catch(() => {
        // The role list falls back to a small legacy set on failure.
      })
    return () => { cancelled = true }
  }, []);

  const roles = rolesForFamily(catalog, osFamilyFromDetails(form.deviceOs));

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
      const legacyType = roleToLegacyType(form.deviceType, catalog);

      const result = await claimDevice({
        intent_id: form.intentId,
        claim_token: form.claimToken,
        device_name: deviceName,
        device_type: legacyType,
        device_role: form.deviceType,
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
        backendUrl: backendBaseUrl,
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
            <label htmlFor="device_role" className="block text-sm font-medium text-gray-300 mb-1">
              Device Role *
            </label>
            <select
              id="device_role"
              value={form.deviceType}
              onChange={(e) => handleChange('deviceType', e.target.value)}
              required
              disabled={loading}
              className="w-full px-4 py-3 bg-gray-700 border border-gray-600 rounded-lg text-white focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              <option value="" disabled>
                Select a role
              </option>
              {roles.map((role) => (
                <option key={role.key} value={role.key}>
                  {role.label}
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
