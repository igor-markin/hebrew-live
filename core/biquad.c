/* Cascade of biquads (transposed direct form II), state kept by caller. */
void biquad_cascade(float *x, int n, const double *c, double *z, int nsec) {
    for (int s = 0; s < nsec; s++) {
        double b0 = c[5*s], b1 = c[5*s+1], b2 = c[5*s+2], a1 = c[5*s+3], a2 = c[5*s+4];
        double z1 = z[2*s], z2 = z[2*s+1];
        for (int i = 0; i < n; i++) {
            double v = x[i], o = b0 * v + z1;
            z1 = b1 * v - a1 * o + z2; z2 = b2 * v - a2 * o; x[i] = (float)o;
        }
        z[2*s] = z1; z[2*s+1] = z2;
    }
}
