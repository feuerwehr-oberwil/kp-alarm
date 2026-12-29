# What R8 may not rename or drop in the release build. Capacitor brings the rules for the plugins and their methods, Google's
# libraries theirs, and Android those for the manifest.

# A crash report names lines; the mapping file turns them back into the source.
-keepattributes SourceFile,LineNumberTable
-renamesourcefileattribute SourceFile
