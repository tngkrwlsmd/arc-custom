package com.danielealbano.androidremotecontrolmcp.services.update

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Build
import com.danielealbano.androidremotecontrolmcp.utils.Logger

/** Handles Android's mandatory install-confirmation handoff for a normal, non-privileged app. */
class UpdateInstallReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val confirmation = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                } else {
                    intent.getParcelableExtra(Intent.EXTRA_INTENT)
                }
                confirmation?.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                if (confirmation != null) {
                    runCatching { context.startActivity(confirmation) }
                        .onFailure { Logger.w(TAG, "Could not open Android install confirmation") }
                }
            }
            PackageInstaller.STATUS_SUCCESS -> Logger.i(TAG, "ARC update installation completed")
            else -> Logger.w(TAG, "Android package installer did not complete the ARC update")
        }
    }

    companion object {
        const val ACTION_INSTALL_STATUS = "com.danielealbano.androidremotecontrolmcp.ACTION_INSTALL_STATUS"
        private const val TAG = "MCP:UpdateInstaller"
    }
}
