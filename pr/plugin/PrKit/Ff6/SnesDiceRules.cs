namespace PrKit.Ff6
{
    // The Dice weapons' roll on the SNES (US C2/4158). Two dice come from one random number, its low and its high four
    // bits, each divided by six: 1 to 4 come up 3 times in 16, 5 and 6 twice. The third die is the game's timer (0-59)
    // divided by six. The hit is the faces multiplied, x 2 x the level, and x the face again when three dice match.
    // The Pixel Remaster rolls every face as often as the others, and multiplies by the face for a pair of two dice as
    // well.
    public static class SnesDiceRules
    {
        public static int[] Faces(int dice, int number, int timer)
        {
            int low = (number & 15) % 6 + 1, high = (number % 0x60 >> 4) + 1;
            return dice >= 3 ? new[] { low, high, timer % 6 + 1 } : new[] { low, high };
        }

        public static bool Triple(int[] faces) => faces.Length >= 3 && faces[0] == faces[1] && faces[1] == faces[2];

        public static int Damage(int[] faces, int level)
        {
            int v = 2 * level;
            foreach (int f in faces) v *= f;
            return Triple(faces) ? v * faces[0] : v;
        }
    }
}
