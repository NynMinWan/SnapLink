package com.snaplink.app

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.SweepGradient
import android.util.AttributeSet
import android.view.View
import android.view.animation.LinearInterpolator
import android.view.animation.OvershootInterpolator

/**
 * Circular portrait avatar surrounded by a silky rotating pastel-ice-pink halo ring.
 * Animates gently at the display refresh rate (60/120Hz) and pulses on tap / events.
 */
class AvatarHaloView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    private var avatarBitmap: Bitmap? = null
    private var avatarShader: BitmapShader? = null
    private val shaderMatrix = Matrix()
    private val haloMatrix = Matrix()
    private val avatarRect = RectF()

    private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        alpha = 90
    }
    private val imagePaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        color = Color.parseColor("#0B1220")
    }

    private var haloGradient: SweepGradient? = null
    private var angleDeg = 0f
    private var pulseScale = 1f

    private val rotateAnimator = ValueAnimator.ofFloat(0f, 360f).apply {
        duration = 4200L
        repeatCount = ValueAnimator.INFINITE
        interpolator = LinearInterpolator()
        addUpdateListener {
            angleDeg = it.animatedValue as Float
            invalidate()
        }
    }

    init {
        avatarBitmap = BitmapFactory.decodeResource(resources, R.drawable.icon_phone_avatar)
        avatarBitmap?.let {
            avatarShader = BitmapShader(it, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
            imagePaint.shader = avatarShader
        }
        isClickable = true
        setOnClickListener { pulse() }
    }

    fun playEntranceAnimation() {
        scaleX = 0.55f
        scaleY = 0.55f
        alpha = 0f
        animate()
            .scaleX(1f)
            .scaleY(1f)
            .alpha(1f)
            .setDuration(620L)
            .setInterpolator(OvershootInterpolator(2.1f))
            .start()
    }

    fun pulse() {
        ValueAnimator.ofFloat(1f, 1.14f, 1f).apply {
            duration = 420L
            interpolator = OvershootInterpolator(1.5f)
            addUpdateListener {
                pulseScale = it.animatedValue as Float
                invalidate()
            }
            start()
        }
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        val cx = w / 2f
        val cy = h / 2f
        val size = minOf(w, h).toFloat()

        haloGradient = SweepGradient(
            cx,
            cy,
            intArrayOf(
                Color.parseColor("#7DD3FC"), // ice blue
                Color.parseColor("#C4B5FD"), // soft lavender
                Color.parseColor("#F9A8D4"), // pastel pink
                Color.parseColor("#FEF3C7"), // cream glow
                Color.parseColor("#38BDF8"), // bright cyan
                Color.parseColor("#7DD3FC")
            ),
            null
        )
        ringPaint.shader = haloGradient
        ringPaint.strokeWidth = size * 0.058f
        glowPaint.shader = haloGradient
        glowPaint.strokeWidth = size * 0.12f
        borderPaint.strokeWidth = size * 0.045f

        val pad = size * 0.11f
        avatarRect.set(cx - size / 2f + pad, cy - size / 2f + pad, cx + size / 2f - pad, cy + size / 2f - pad)

        avatarBitmap?.let { bmp ->
            val scale = maxOf(avatarRect.width() / bmp.width, avatarRect.height() / bmp.height)
            val dx = avatarRect.centerX() - (bmp.width * scale) / 2f
            val dy = avatarRect.centerY() - (bmp.height * scale) / 2f
            shaderMatrix.setScale(scale, scale)
            shaderMatrix.postTranslate(dx, dy)
            avatarShader?.setLocalMatrix(shaderMatrix)
        }
    }

    override fun onDraw(canvas: Canvas) {
        val cx = width / 2f
        val cy = height / 2f
        val size = minOf(width, height).toFloat()
        if (size <= 0f) return

        canvas.save()
        canvas.scale(pulseScale, pulseScale, cx, cy)

        haloMatrix.setRotate(angleDeg, cx, cy)
        haloGradient?.setLocalMatrix(haloMatrix)

        val ringRadius = size / 2f - ringPaint.strokeWidth * 1.15f
        canvas.drawCircle(cx, cy, ringRadius, glowPaint)
        canvas.drawCircle(cx, cy, ringRadius, ringPaint)

        // Subtle dark inner separator so portrait pops cleanly
        val innerRadius = avatarRect.width() / 2f
        canvas.drawCircle(cx, cy, innerRadius + borderPaint.strokeWidth * 0.4f, borderPaint)

        // Circular portrait
        if (avatarShader != null) {
            canvas.drawCircle(cx, cy, innerRadius, imagePaint)
        }
        canvas.restore()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (!rotateAnimator.isStarted) rotateAnimator.start()
    }

    override fun onDetachedFromWindow() {
        rotateAnimator.cancel()
        super.onDetachedFromWindow()
    }
}
