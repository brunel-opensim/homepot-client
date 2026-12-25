import React from 'react';
import {
  Activity,
  Box,
  Cpu,
  Laptop,
  Monitor,
  Printer,
  Router,
  ScanLine,
  ShoppingCart,
  Smartphone,
  Tablet,
  Tv,
} from 'lucide-react';

const ROLE_ICONS = {
  pos: ShoppingCart,
  self_service_kiosk: Monitor,
  kitchen_display: Tv,
  printer: Printer,
  desktop: Monitor,
  laptop: Laptop,
  tablet: Tablet,
  phone: Smartphone,
  scanner: ScanLine,
  sensor: Activity,
  controller: Cpu,
  gateway: Router,
  other: Box,
};

const RoleIcon = ({ role, size = 'w-4 h-4', className = '' }) => {
  const Icon = ROLE_ICONS[role] || Box;
  return <Icon className={`${size} ${className}`} />;
};

export default RoleIcon;
