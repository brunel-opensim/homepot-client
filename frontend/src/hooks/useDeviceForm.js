import { useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import useDeviceCatalog from '@/hooks/useDeviceCatalog';
import useFormData from '@/hooks/useFormData';

const INITIAL_DEVICE_FORM = {
  name: '',
  device_id: '',
  device_role: '',
  os_details: '',
  site_id: '',
  ip_address: '',
  mac_address: '',
  firmware_version: '',
};

/**
 * Shared navigation, catalog, form state, and site list state for the device
 * registration and settings pages.
 */
export default function useDeviceForm() {
  const navigate = useNavigate();
  const location = useLocation();
  const catalog = useDeviceCatalog();
  const [formData, setFormData, handleChange] = useFormData(INITIAL_DEVICE_FORM);
  const [sites, setSites] = useState([]);

  return {
    navigate,
    location,
    catalog,
    formData,
    setFormData,
    handleChange,
    sites,
    setSites,
  };
}
