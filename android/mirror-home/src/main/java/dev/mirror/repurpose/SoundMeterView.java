package dev.mirror.repurpose;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.SystemClock;
import android.view.View;

/** Draws the {@link SoundMeter}. It asks for frames only while something is heard. */
final class SoundMeterView extends View {
    private static final int GREY = Color.rgb(140, 137, 130);
    private static final int GREEN = Color.rgb(120, 232, 196);
    /** Sizes in dp. */
    static final float WIDTH = 342f;
    static final float HEIGHT = 83f;
    private static final float BAR = 16f / 3f;
    private static final float APART = 14f;

    private final SoundMeter meter;
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF bar = new RectF();

    SoundMeterView(Context context, SoundMeter meter) {
        super(context);
        this.meter = meter;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        meter.frame(SystemClock.elapsedRealtime());
        float density = getResources().getDisplayMetrics().density;
        float half = BAR * density / 2f;
        float middle = getHeight() / 2f;
        float green = meter.green();
        float bright = meter.brightness();
        paint.setColor(Color.rgb(
                mix(Color.red(GREY), Color.red(GREEN), green, bright),
                mix(Color.green(GREY), Color.green(GREEN), green, bright),
                mix(Color.blue(GREY), Color.blue(GREEN), green, bright)));
        for (int index = 0; index < SoundMeter.BARS; index++) {
            float x = getWidth() / 2f + (index - SoundMeter.BARS / 2) * APART * density;
            float tall = meter.height(index) * HEIGHT * density / 2f;
            bar.set(x - half, middle - tall, x + half, middle + tall);
            canvas.drawRoundRect(bar, half, half, paint);
        }
        if (!meter.still()) {
            postInvalidateOnAnimation();
        }
    }

    private static int mix(int from, int to, float share, float bright) {
        return Math.round((from + (to - from) * share) * bright);
    }
}