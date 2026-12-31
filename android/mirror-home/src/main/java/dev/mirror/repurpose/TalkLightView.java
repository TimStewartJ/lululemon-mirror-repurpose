package dev.mirror.repurpose;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.os.SystemClock;
import android.view.View;

/**
 * The {@link TalkLight} on the glass: a thin line of light along its edge
 * with a glow about it, which starts at the middle of the foot and runs up
 * both sides. It can be seen from across a room, where words cannot be read.
 *
 * <p>The line and its glow are two bitmaps, each a cross-section of light,
 * bent along the edge as a mesh. That is one piece of work for the graphics
 * chip instead of a hundred, and the view asks for a frame only while there
 * is light.
 */
final class TalkLightView extends View {
    /** The colour of the light: a warm white, which a mirror's glass shows as itself. */
    private static final int WARM = Color.rgb(255, 240, 214);
    /** Sizes are given for a glass of this many pixels across. */
    private static final float WIDTH = 1080f;
    private static final float INSET = 15f;
    private static final float CORNER = 34f;
    private static final float STEP = 44f;
    private static final int CORNER_STEPS = 6;
    /** How much of the way the end of the light takes to fade out. */
    private static final float END = 0.035f;
    /** How long a sound takes to run from the foot of the glass to the top, in seconds. */
    private static final float RUN = 0.3f;
    /** How far the glow is drawn, as a multiple of its width. */
    private static final float REACH = 3f;
    private static final int GLOW_PIXELS = 128;
    private static final int LINE_PIXELS = 32;
    /** From frame to frame while the light only runs out. */
    private static final long CALM_MS = 33L;
    private static final int TRAIL = 64;
    /** Frames further apart than this are not of the same light. */
    private static final long LONGEST_FRAME_MS = 500L;

    private final TalkLight light;
    private final Runnable draw = this::postInvalidateOnAnimation;
    private boolean shown;
    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.ANTI_ALIAS_FLAG);
    private final Bitmap glow;
    private final Bitmap line;
    /** The way along the edge from the foot's middle up the left side and up the right: points, normals, and how far. */
    private float[] x = new float[0];
    private float[] y;
    private float[] normalX;
    private float[] normalY;
    private float[] way;
    private float[] vertices;
    private int[] colors;
    private float scale;
    /** The movement of the last frames, for the sound to run along the edge. */
    private final float[] trail = new float[TRAIL];
    private final long[] trailAt = new long[TRAIL];
    private int trailNext;

    TalkLightView(Context context, TalkLight light) {
        super(context);
        this.light = light;
        glow = section(GLOW_PIXELS, REACH, true);
        line = section(LINE_PIXELS, 1f, false);
    }

    /** A cross-section of light: white, and as opaque as the light is bright there. */
    private static Bitmap section(int pixels, float reach, boolean soft) {
        Bitmap section = Bitmap.createBitmap(4, pixels, Bitmap.Config.ARGB_8888);
        for (int row = 0; row < pixels; row++) {
            float off = Math.abs((row + 0.5f) / pixels * 2f - 1f) * reach;
            double strength = soft
                    ? Math.exp(-Math.pow(off, 1.25)) * Math.min(1, (reach - off) / (reach * 0.4))
                    : Math.min(1, (1 - off) * 3);
            int color = Color.argb((int) Math.round(255 * Math.max(0, strength)), 255, 255, 255);
            for (int column = 0; column < 4; column++) {
                section.setPixel(column, row, color);
            }
        }
        return section;
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        shown = true;
        light.watch(draw);
    }

    @Override
    protected void onDetachedFromWindow() {
        shown = false;
        light.unwatch(draw);
        super.onDetachedFromWindow();
    }

    @Override
    protected void onSizeChanged(int width, int height, int oldWidth, int oldHeight) {
        super.onSizeChanged(width, height, oldWidth, oldHeight);
        layOut(width, height);
    }

    private void layOut(int width, int height) {
        scale = width / WIDTH;
        float inset = INSET * scale;
        float corner = CORNER * scale;
        float halfWidth = width / 2f - inset;
        float foot = height - inset;
        float straightAcross = halfWidth - corner;
        float straightUp = height - 2 * inset - 2 * corner;
        float arc = (float) (Math.PI / 2 * corner);
        float whole = 2 * straightAcross + straightUp + 2 * arc;
        int across = Math.max(1, Math.round(straightAcross / (STEP * scale)));
        int up = Math.max(1, Math.round(straightUp / (STEP * scale)));
        int half = 2 * across + up + 2 * CORNER_STEPS;
        int count = 2 * half + 1;
        x = new float[count];
        y = new float[count];
        normalX = new float[count];
        normalY = new float[count];
        way = new float[count];
        vertices = new float[count * 4];
        colors = new int[count * 2];
        for (int step = 0; step <= half; step++) {
            float px;
            float py;
            float nx = 0f;
            float ny = 0f;
            float along;
            int left = step;
            if (left <= across) {
                along = straightAcross * left / across;
                px = along;
                py = foot;
                ny = 1f;
            } else if ((left -= across) <= CORNER_STEPS) {
                double angle = Math.PI / 2 * left / CORNER_STEPS;
                nx = (float) Math.sin(angle);
                ny = (float) Math.cos(angle);
                px = straightAcross + corner * nx;
                py = foot - corner + corner * ny;
                along = straightAcross + arc * left / CORNER_STEPS;
            } else if ((left -= CORNER_STEPS) <= up) {
                float risen = straightUp * left / up;
                px = halfWidth;
                py = foot - corner - risen;
                nx = 1f;
                along = straightAcross + arc + risen;
            } else if ((left -= up) <= CORNER_STEPS) {
                double angle = Math.PI / 2 * left / CORNER_STEPS;
                nx = (float) Math.cos(angle);
                ny = (float) -Math.sin(angle);
                px = straightAcross + corner * nx;
                py = inset + corner + corner * ny;
                along = straightAcross + arc + straightUp + arc * left / CORNER_STEPS;
            } else {
                left -= CORNER_STEPS;
                px = straightAcross * (1f - left / (float) across);
                py = inset;
                ny = -1f;
                along = whole - px;
            }
            for (int side = -1; side <= 1; side += 2) {
                int index = half + side * step;
                x[index] = width / 2f + side * px;
                y[index] = py;
                normalX[index] = side * nx;
                normalY[index] = ny;
                way[index] = along / whole;
            }
        }
    }

    @Override
    protected void onDraw(Canvas canvas) {
        if (!shown) {
            return;
        }
        long now = SystemClock.elapsedRealtime();
        light.frame(now);
        if (light.dark() || x.length == 0) {
            say(false);
            return;
        }
        say(light.on());
        trail[trailNext] = light.movement();
        trailAt[trailNext] = now;
        trailNext = (trailNext + 1) % TRAIL;
        draw(canvas, glow, now, true);
        draw(canvas, line, now, false);
        if (light.calm()) {
            postInvalidateDelayed(CALM_MS);
        } else {
            postInvalidateOnAnimation();
        }
    }

    private void draw(Canvas canvas, Bitmap section, long now, boolean soft) {
        int count = x.length;
        float inset = INSET * scale;
        for (int index = 0; index < count; index++) {
            float moved = movement(now - Math.round(1000 * RUN * way[index]));
            float wide = scale * (soft ? REACH * (12f + 24f * moved) : 4.4f + 3.2f * moved);
            float strength = light.brightness() * end(way[index]) * (soft ? 0.34f + 0.46f * moved : 1f);
            vertices[2 * index] = x[index] + normalX[index] * wide;
            vertices[2 * index + 1] = y[index] + normalY[index] * wide;
            // Inwards the glow is wider than the corners are round: there it stops at the corner of
            // what is lit, for both edges, or it would fold over itself.
            float box = inset + wide;
            vertices[2 * (count + index)] =
                    within(x[index] - normalX[index] * wide, box, getWidth() - box);
            vertices[2 * (count + index) + 1] =
                    within(y[index] - normalY[index] * wide, box, getHeight() - box);
            int color = (Math.round(255 * Math.max(0f, Math.min(1f, strength))) << 24) | (WARM & 0xFFFFFF);
            colors[index] = color;
            colors[count + index] = color;
        }
        canvas.drawBitmapMesh(section, count - 1, 1, vertices, 0, colors, 0, paint);
    }

    private static float within(float value, float least, float most) {
        return Math.max(least, Math.min(most, value));
    }

    /** How much of the light there is so far along: all of it, down to none past where it ends. */
    private float end(float along) {
        return Math.max(0f, Math.min(1f, (light.lit() * (1f + END) - along) / END));
    }

    /** How the light moved at a moment that has just passed. */
    private float movement(long at) {
        int later = (trailNext - 1 + TRAIL) % TRAIL;
        for (int back = 1; back < TRAIL && trailAt[later] > at; back++) {
            int earlier = (later - 1 + TRAIL) % TRAIL;
            if (trailAt[earlier] <= at) {
                long between = trailAt[later] - trailAt[earlier];
                // What is left from the last time there was light has nothing to do with this.
                return between > LONGEST_FRAME_MS ? 0f : trail[earlier]
                        + (trail[later] - trail[earlier]) * (at - trailAt[earlier]) / between;
            }
            later = earlier;
        }
        return trail[later];
    }

    /** For whoever cannot see it, and for the validation suite, which reads the glass this way. */
    private void say(boolean talk) {
        CharSequence said = getContentDescription();
        if (talk != (said != null)) {
            setContentDescription(talk ? "Talk now" : null);
        }
    }
}