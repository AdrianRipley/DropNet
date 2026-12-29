// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.smoke;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.app.Instrumentation;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Matrix;
import android.net.Uri;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;
import java.util.function.Predicate;

/** A separate APK. No references to app classes or test hooks that could change what R8 keeps. */
public final class ReleaseSmoke extends Instrumentation {
    private String contact;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        contact = args.getString("code");
        start();
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            AccessibilityServiceInfo info = getUiAutomation().getServiceInfo();
            info.flags |= AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
            getUiAutomation().setServiceInfo(info);
            Context app = getTargetContext();
            String pkg = app.getPackageName();
            app.startActivity(app.getPackageManager().getLaunchIntentForPackage(pkg)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            tap("not_now");
            see("empty_no_contacts_title");
            tap("tab_contacts");
            tap("my_code_title");
            see("my_code_picture");
            checkQr();

            app.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(contact)).setPackage(pkg)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            see("code_received");
            type("Test");
            tap("add");
            see("contact_pending");
            tap("number_same");
            tap("confirm_yes");
            tap("message_write");
            see("send");
            type("Smoke");
            tap("send");
            String waiting = words("state_waiting");
            await("saved message", n -> {
                String row = String.valueOf(n.getContentDescription());
                return row.contains("\nSmoke\n") && row.contains(waiting);
            });
            result.putString("dropnet_status", "passed");
            finish(Activity.RESULT_OK, result);
        } catch (Throwable problem) {
            result.putString("stream", android.util.Log.getStackTraceString(problem));
            finish(Activity.RESULT_CANCELED, result);
        }
    }

    private String words(String key) {
        Context app = getTargetContext();
        return app.getString(app.getResources().getIdentifier(key, "string", app.getPackageName()));
    }

    private AccessibilityNodeInfo find(AccessibilityNodeInfo node, Predicate<AccessibilityNodeInfo> match) {
        if (node == null || match.test(node)) return node;
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo hit = find(node.getChild(i), match);
            if (hit != null) return hit;
        }
        return null;
    }

    private void await(String step, Predicate<AccessibilityNodeInfo> match) {
        long end = SystemClock.uptimeMillis() + 15000;
        while (SystemClock.uptimeMillis() < end) {
            AccessibilityNodeInfo root = getUiAutomation().getRootInActiveWindow();
            if (find(root, match) != null) return;
            if (step.equals("not_now") || step.equals("number_same")) {
                AccessibilityNodeInfo page = find(root, AccessibilityNodeInfo::isScrollable);
                if (page != null) page.performAction(AccessibilityNodeInfo.ACTION_SCROLL_FORWARD);
            }
            SystemClock.sleep(100);
        }
        throw new AssertionError(step);
    }

    private void see(String key) { locate(key, false); }
    private void tap(String key) { locate(key, true); }

    private void locate(String key, boolean click) {
        String label = words(key);
        await(key, node -> {
            String text = String.valueOf(node.getText());
            String description = String.valueOf(node.getContentDescription());
            if (!text.equals(label) && !text.startsWith(label + "\n")
                    && !description.equals(label) && !description.startsWith(label + "\n")) return false;
            if (!click) return true;
            while (node != null && !node.isClickable()) node = node.getParent();
            return node != null && node.isEnabled() && node.performAction(AccessibilityNodeInfo.ACTION_CLICK);
        });
    }

    private void type(String text) {
        Bundle data = new Bundle();
        data.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        await("edit", node -> node.isEditable() && node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, data));
    }

    private void checkQr() {
        long end = SystemClock.uptimeMillis() + 15000;
        int angle = 0;
        while (SystemClock.uptimeMillis() < end) {
            SystemClock.sleep(200);
            Bitmap shot = getUiAutomation().takeScreenshot();
            if (shot == null) continue;
            Bitmap copy = shot.copy(Bitmap.Config.ARGB_8888, false);
            shot.recycle();
            // As in ScreenDriver, vary the angle for codes that fail to decode head-on.
            Matrix turn = new Matrix();
            turn.setRotate(angle++ % 6 * 3f);
            Bitmap screen = Bitmap.createBitmap(copy, 0, 0, copy.getWidth(), copy.getHeight(), turn, true);
            try {
                int w = screen.getWidth(), h = screen.getHeight();
                int[] pixels = new int[w * h];
                screen.getPixels(pixels, 0, w, 0, 0, w, h);
                BinaryBitmap image = new BinaryBitmap(new HybridBinarizer(new RGBLuminanceSource(w, h, pixels)));
                String code = new QRCodeReader().decode(image).getText();
                if (code.matches("dropnet:1:[A-Za-z0-9_-]{86}") && !code.equals(contact)) return;
                throw new AssertionError("Unexpected identity");
            } catch (ReaderException drawing) {
                // The QR bitmap is drawn asynchronously.
            } finally {
                screen.recycle();
                if (copy != screen) copy.recycle();
            }
        }
        throw new AssertionError("No readable identity QR code");
    }
}
