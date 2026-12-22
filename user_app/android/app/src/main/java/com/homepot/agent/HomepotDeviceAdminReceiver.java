package com.homepot.agent;

import android.app.admin.DeviceAdminReceiver;
import android.content.ComponentName;
import android.content.Context;

/**
 * Device admin component for HOMEPOT Agent.
 *
 * <p>Activating it as a device admin (the user taps Activate once) lets the
 * agent lock the screen with {@code DevicePolicyManager.lockNow()} and set the
 * screen-lock timeout. Provisioning it as the device owner ({@code adb shell
 * dpm set-device-owner
 * com.homepot.agent/.HomepotDeviceAdminReceiver}) additionally allows reboot,
 * password policy, brightness, app hide/suspend policies, and background app
 * launch. Without the needed role, the related commands return an explicit
 * error instead of a false success.
 */
public class HomepotDeviceAdminReceiver extends DeviceAdminReceiver {

    /** Component name used for every DevicePolicyManager call. */
    static ComponentName component(Context context) {
        return new ComponentName(context, HomepotDeviceAdminReceiver.class);
    }
}
