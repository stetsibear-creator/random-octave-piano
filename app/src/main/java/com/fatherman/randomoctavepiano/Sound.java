package com.fatherman.randomoctavepiano;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.os.Process;
import android.util.Base64;
import android.webkit.JavascriptInterface;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Iterator;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentLinkedQueue;

/**
 * The piano's sound, played through Android's low-latency output. The web page's own sound engine
 * holds sound back about 0.2 s. This does the few things the page asks of it (volume changes over
 * time, recordings with loops, two computer tones) under the same names, so the page's logic is
 * unchanged. The page sends commands; one thread mixes them.
 */
final class Sound {
    private final int rate;
    private final int burst;
    private final ConcurrentLinkedQueue<Runnable> todo = new ConcurrentLinkedQueue<>();
    private final ConcurrentHashMap<Integer, short[]> buffers = new ConcurrentHashMap<>();

    // only the mixing thread touches these
    private final HashMap<Integer, Node> nodes = new HashMap<>();
    private final ArrayList<Source> sources = new ArrayList<>();

    private volatile long frames;          // mixed so far: the clock the page schedules by
    private volatile boolean running;
    private Thread thread;

    Sound(Context context) {
        AudioManager am = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        rate = number(am.getProperty(AudioManager.PROPERTY_OUTPUT_SAMPLE_RATE), 48000);
        burst = Math.min(960, Math.max(64, number(am.getProperty(AudioManager.PROPERTY_OUTPUT_FRAMES_PER_BUFFER), 240)));
    }

    private static int number(String s, int otherwise) {
        try {
            int n = Integer.parseInt(s);
            return n > 0 ? n : otherwise;
        } catch (NumberFormatException e) {
            return otherwise;
        }
    }

    // ---- the app's side

    synchronized void resume() {
        if (running) return;
        running = true;
        thread = new Thread(this::mix, "piano-sound");
        thread.start();
    }

    synchronized void pause() {
        running = false;
        if (thread != null) {
            try {
                thread.join(500);
            } catch (InterruptedException ignored) {
            }
            thread = null;
        }
        sources.clear();       // the mixing thread has stopped; nothing should carry on when the app comes back
    }

    // ---- the page's side

    @JavascriptInterface
    public int rate() {
        return rate;
    }

    @JavascriptInterface
    public double now() {
        return frames / (double) rate;
    }

    /** A recording, already decoded by the page: 16-bit mono at this output's rate. */
    @JavascriptInterface
    public void buffer(int id, String base64) {
        ByteBuffer bytes = ByteBuffer.wrap(Base64.decode(base64, Base64.DEFAULT)).order(ByteOrder.LITTLE_ENDIAN);
        short[] s = new short[bytes.remaining() / 2];
        bytes.asShortBuffer().get(s);
        buffers.put(id, s);
    }

    @JavascriptInterface
    public void connect(int id, int to) {
        todo.add(() -> node(id).to = to);
    }

    @JavascriptInterface
    public void value(int id, double v) {
        todo.add(() -> {
            Node n = node(id);
            n.events.clear();
            n.base = v;
            n.since = now();
        });
    }

    /** kind: 0 set, 1 straight ramp, 2 curved (exponential) ramp, 3 glide towards. */
    @JavascriptInterface
    public void auto(int id, int kind, double v, double t, double tau) {
        todo.add(() -> node(id).events.add(new double[]{kind, v, t, tau}));
    }

    @JavascriptInterface
    public void start(int id, double when, double offset, int buffer, double speed,
                      boolean loop, double loopStart, double loopEnd) {
        todo.add(() -> {
            Source s = new Source();
            s.id = id;
            s.data = buffers.get(buffer);
            if (s.data == null) return;
            s.when = when;
            s.pos = offset * rate;
            s.step = speed;
            s.loop = loop && loopEnd > loopStart;
            s.loopStart = loopStart * rate;
            s.loopEnd = Math.min(loopEnd * rate, s.data.length - 1);
            sources.add(s);
        });
    }

    @JavascriptInterface
    public void tone(int id, boolean triangle, double hz, double when) {
        todo.add(() -> {
            Source s = new Source();
            s.id = id;
            s.triangle = triangle;
            s.when = when;
            s.step = hz / rate;
            sources.add(s);
        });
    }

    @JavascriptInterface
    public void stop(int id, double t) {
        todo.add(() -> {
            for (Source s : sources) if (s.id == id) s.until = t;
        });
    }

    // ---- mixing

    private Node node(int id) {
        Node n = nodes.get(id);
        if (n == null) {
            n = new Node();
            n.born = now();
            n.since = n.born;
            nodes.put(id, n);
        }
        return n;
    }

    /** A volume control. Its value can change over time. */
    private final class Node {
        int to = -1;
        double base = 1, since, born;
        final ArrayList<double[]> events = new ArrayList<>();
        final float[] level = new float[burst];
        long filled = -1;

        double at(double time) {
            double v = base, from = since;
            for (int i = 0; i < events.size(); i++) {
                double[] e = events.get(i);
                int kind = (int) e[0];
                double to = e[1], t = e[2];
                if (kind == 0) {
                    if (time < t) return v;
                    v = to;
                    from = t;
                } else if (kind == 1 || kind == 2) {
                    if (time < t) {
                        double f = t > from ? Math.max(0, (time - from) / (t - from)) : 1;
                        if (kind == 2 && v > 0 && to > 0) return v * Math.pow(to / v, f);
                        return v + (to - v) * f;
                    }
                    v = to;
                    from = t;
                } else {
                    if (time < t) return v;
                    double[] next = i + 1 < events.size() ? events.get(i + 1) : null;
                    double end = next != null && time >= next[2] ? next[2] : time;
                    v = to + (v - to) * Math.exp(-(end - t) / Math.max(1e-4, e[3]));
                    from = end;
                }
            }
            return v;
        }

        /** Folds finished changes into the starting value, so the list stays short. */
        void tidy(double time) {
            while (!events.isEmpty()) {
                double[] e = events.get(0);
                double until;
                if (events.size() > 1 && events.get(1)[2] <= time) until = e[0] == 3 ? events.get(1)[2] : e[2];
                else if (e[0] != 3 && e[2] <= time) until = e[2];
                else return;
                double v = e[0] == 3
                        ? e[1] + (base - e[1]) * Math.exp(-(until - e[2]) / Math.max(1e-4, e[3]))
                        : e[1];
                base = v;
                since = until;
                events.remove(0);
            }
        }

        float[] block(long first) {
            if (filled != first) {
                filled = first;
                double t0 = first / (double) rate;
                tidy(t0);
                if (events.isEmpty()) {
                    java.util.Arrays.fill(level, (float) base);
                } else {
                    // worked out every 16 frames, straight lines in between
                    float a = (float) at(t0);
                    for (int i = 0; i < burst; i += 16) {
                        int n = Math.min(16, burst - i);
                        float b = (float) at((first + i + n) / (double) rate);
                        for (int k = 0; k < n; k++) level[i + k] = a + (b - a) * k / n;
                        a = b;
                    }
                }
            }
            return level;
        }
    }

    /** Something that makes sound: a recording or a computer tone. */
    private static final class Source {
        int id;
        short[] data;                    // null for a computer tone
        boolean triangle, loop;
        double when, until = Double.MAX_VALUE, pos, step, loopStart, loopEnd;
    }

    /** Adds one source into the mix through its chain of volume controls. False when it has finished. */
    private boolean add(Source s, float[] mix, float[] one, long first) {
        double t0 = first / (double) rate;
        if (s.until <= t0) return false;
        int i = s.when > t0 ? (int) Math.min(burst, Math.ceil((s.when - t0) * rate)) : 0;
        int stopAt = s.until == Double.MAX_VALUE ? burst
                : (int) Math.max(0, Math.min(burst, (s.until - t0) * rate));
        java.util.Arrays.fill(one, 0f);
        boolean more = true;
        for (; i < stopAt; i++) {
            if (s.data == null) {
                double p = s.pos;                                  // 0..1 through one wave
                one[i] = (float) (s.triangle
                        ? (p < 0.25 ? 4 * p : p < 0.75 ? 2 - 4 * p : 4 * p - 4)
                        : Math.sin(2 * Math.PI * p));
                s.pos += s.step;
                if (s.pos >= 1) s.pos -= 1;
            } else {
                if (s.loop && s.pos >= s.loopEnd) s.pos -= s.loopEnd - s.loopStart;
                int k = (int) s.pos;
                if (k < 0 || k >= s.data.length - 1) {
                    more = false;
                    break;
                }
                float f = (float) (s.pos - k);
                one[i] = (s.data[k] + (s.data[k + 1] - s.data[k]) * f) / 32768f;
                s.pos += s.step;
            }
        }
        for (int id = s.id, hops = 0; hops < 12; hops++) {
            Node n = nodes.get(id);
            if (n != null && id != s.id) {
                float[] g = n.block(first);
                for (int k = 0; k < burst; k++) one[k] *= g[k];
            }
            if (n == null || n.to <= 0) break;                     // 0 is the speaker
            id = n.to;
        }
        for (int k = 0; k < burst; k++) mix[k] += one[k];
        return more;
    }

    private void mix() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO);
        AudioTrack track = null;
        try {
            track = open();
            float[] mix = new float[burst], one = new float[burst];
            short[] out = new short[burst];
            // takes the harsh edge off (same low-pass the page used: 7000 Hz, Q -3 dB)
            double w = 2 * Math.PI * Math.min(7000, rate * 0.45) / rate;
            double alpha = Math.sin(w) / (2 * Math.pow(10, -3 / 20.0)), cos = Math.cos(w), a0 = 1 + alpha;
            double b0 = (1 - cos) / 2 / a0, b1 = (1 - cos) / a0, b2 = b0, a1 = -2 * cos / a0, a2 = (1 - alpha) / a0;
            double x1 = 0, x2 = 0, y1 = 0, y2 = 0;
            int underruns = 0, size = burst * 2;
            long tidied = 0;
            track.play();
            while (running) {
                for (Runnable r; (r = todo.poll()) != null; ) r.run();
                long first = frames;
                java.util.Arrays.fill(mix, 0f);
                for (Iterator<Source> it = sources.iterator(); it.hasNext(); ) {
                    if (!add(it.next(), mix, one, first)) it.remove();
                }
                for (int i = 0; i < burst; i++) {
                    double x = mix[i];
                    double y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
                    if (Math.abs(y) < 1e-12) y = 0;
                    x2 = x1;
                    x1 = x;
                    y2 = y1;
                    y1 = y;
                    double a = Math.abs(y);                        // only peaks that would distort are rounded off
                    if (a > 0.9) a = 0.9 + 0.1 * Math.tanh((a - 0.9) / 0.1);
                    out[i] = (short) Math.round(Math.copySign(Math.min(a, 1), y) * 32767);
                }
                if (track.write(out, 0, burst) < 0) {              // the output went away: open a new one
                    track.release();
                    track = open();
                    track.play();
                    size = burst * 2;
                    underruns = 0;
                }
                frames = first + burst;
                // if the phone can't keep up (crackle), allow a little more in the queue
                int u = track.getUnderrunCount();
                if (u > underruns) {
                    underruns = u;
                    if (size < burst * 8 && frames > rate / 2) {
                        size += burst;
                        track.setBufferSizeInFrames(size);
                    }
                }
                // forget volume controls nothing uses any more
                if (first - tidied > rate * 10L) {
                    tidied = first;
                    prune(first / (double) rate);
                }
            }
        } catch (RuntimeException e) {
            android.util.Log.e("Octaves", "sound stopped", e);
            running = false;
        } finally {
            if (track != null) track.release();
        }
    }

    private void prune(double time) {
        java.util.HashSet<Integer> used = new java.util.HashSet<>();
        for (Source s : sources) {
            for (int id = s.id, hops = 0; hops < 12; hops++) {
                used.add(id);
                Node n = nodes.get(id);
                if (n == null || n.to <= 0) break;
                id = n.to;
            }
        }
        // "to == 0" is the page's one main volume, which must stay
        nodes.entrySet().removeIf(e -> e.getValue().to != 0 && !used.contains(e.getKey())
                && time - e.getValue().born > 600);
    }

    private AudioTrack open() {
        int min = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT);
        AudioTrack t = new AudioTrack.Builder()
                .setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_GAME)       // plays on the media volume, without delay
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build())
                .setAudioFormat(new AudioFormat.Builder()
                        .setSampleRate(rate)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                        .build())
                .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setBufferSizeInBytes(Math.max(min, burst * 2 * 8))
                .build();
        t.setBufferSizeInFrames(burst * 2);
        return t;
    }
}
