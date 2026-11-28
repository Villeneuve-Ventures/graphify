Give EVERY FILE_LIST path read evidence. Report the exact number of lines read
for text and pages read for a PDF in the top-level "coverage" object. Report 0
for a non-image source you never opened and emit nothing for it. Never derive
claims from a filename or from unread material. List image paths in
"viewed_images" only after you inspected those images with vision. Include
individual paths in "completed_sources" only after a successful complete
read and extraction, even when a file yields zero records. An unopened file
does not qualify. Report a truly empty text file as completed with 0 lines
only after opening it. Copy the absolute paths from FILE_LIST verbatim.
